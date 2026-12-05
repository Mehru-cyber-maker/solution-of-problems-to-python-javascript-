"""Dataset builder (FR-15): join ``mav:messages`` with ``mav:labels`` into labelled windows.

Windows come from :func:`dronenet_common.features.iter_windows` - the single feature
implementation that inference also uses (FR-16): one window per drone link every 100 ms, covering
the last 1 s.

**Labelling (time interval + attacker endpoint).** Labels are paired into attack intervals
``[start, end]`` (same run, type, target and attacker). A window on drone ``d`` gets an attack class
iff it contains at least one packet from that attack's endpoint ``(ip, port)`` on ``d``'s link
inside the interval (with a small clock-skew tolerance). Every other window is ``normal`` - also
the windows of a running attack that carry no attack packet (e.g. between the bursts of a 0.3 Hz
mission upload), because nothing in them is evidence.

**Groups (for run-level splitting, FR-17).** Each attack run (one ``run_id``) owns the windows in
``[first start - lead_s, last end + tail_s]``; its normal windows (prelude, tail, other drones) stay
in the run's group, so a run is never split between train and test. Windows outside every run form
normal groups, one per contiguous stretch of traffic. Seed and parameter set come from dataset
scenario IDs (``ds-<type>-<param set>-<seed>``, see ``attacks.dataset``).

The dataset hash fingerprints the rows, the feature list and the feature version, so a result can
be traced to the exact data it came from (M-16).
"""

from __future__ import annotations

import bisect
import hashlib
import json
import logging
import math
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from dronenet_common import AttackType, Label, LabelPhase
from dronenet_common.features import (
    FEATURE_NAMES,
    FEATURES_VERSION,
    HOP_S,
    WINDOW_S,
    FeatureContext,
    iter_windows,
)
from ml.io import Msg

log = logging.getLogger("ml.dataset")

SCENARIO_RE = re.compile(r"^ds-(?P<type>[a-z_]+)-(?P<pset>\d+)-(?P<seed>\d+)$")
CLASSES: tuple[str, ...] = tuple(a.value for a in AttackType)  # 9 classes, "normal" first
NORMAL = AttackType.NORMAL.value
META_COLUMNS: tuple[str, ...] = (
    "group",
    "group_kind",
    "group_start",
    "run_id",
    "scenario_id",
    "run_attack_type",
    "seed",
    "param_set",
    "train_only",
    "drone_id",
    "window_end",
    "n_messages",
    "n_attack_msgs",
    "label",
)


@dataclass(frozen=True)
class Interval:
    """One labelled attack phase."""

    run_id: str
    scenario_id: str
    attack_type: str
    target: int
    attacker: tuple[str, int]
    attacker_sys_id: int
    start: float
    end: float
    seed: int | None
    param_set: int | None


@dataclass(frozen=True)
class BuildOptions:
    lead_s: float = 5.0  # run span starts this long before the first label start
    tail_s: float = 5.0  # ... and ends this long after the last label end
    skew_s: float = 0.5  # tolerance between the attacker's clock and the sensor's capture time
    block_gap_s: float = 2.0  # silence longer than this splits the recording into blocks


@dataclass
class Dataset:
    frame: pd.DataFrame
    card: dict[str, Any] = field(default_factory=dict)

    @property
    def features(self) -> pd.DataFrame:
        return self.frame[list(FEATURE_NAMES)]


def _scenario_meta(scenario_id: str) -> tuple[int | None, int | None]:
    m = SCENARIO_RE.match(scenario_id)
    return (int(m["seed"]), int(m["pset"])) if m else (None, None)


def pair_labels(labels: Sequence[Label]) -> list[Interval]:
    """Pair start/end labels into intervals (FR-10 guarantees an ``end`` for every ``start``)."""
    open_: dict[tuple[Any, ...], Label] = {}
    out: list[Interval] = []

    def interval(start: Label, end_ts: float) -> Interval:
        seed, pset = _scenario_meta(start.scenario_id)
        return Interval(
            run_id=str(start.run_id),
            scenario_id=start.scenario_id,
            attack_type=start.attack_type.value,
            target=start.target_sys_id,
            attacker=(start.attacker.ip, start.attacker.port),
            attacker_sys_id=start.attacker.sys_id,
            start=start.ts,
            end=end_ts,
            seed=seed,
            param_set=pset,
        )

    for lbl in sorted(labels, key=lambda x: (x.ts, x.phase != LabelPhase.START)):
        if lbl.attack_type == AttackType.NORMAL:
            continue
        key = (
            str(lbl.run_id),
            lbl.attack_type,
            lbl.target_sys_id,
            lbl.attacker.ip,
            lbl.attacker.port,
        )
        if lbl.phase == LabelPhase.START:
            if key in open_:
                log.warning("label start without end; replaced", extra={"run_id": key[0]})
            open_[key] = lbl
        else:
            start = open_.pop(key, None)
            if start is None:
                log.warning("label end without start; ignored", extra={"run_id": key[0]})
                continue
            out.append(interval(start, lbl.ts))
    for (
        key,
        start,
    ) in open_.items():  # crashed before the end label: bound by the duration param
        duration = start.params.get("duration_s")
        if isinstance(duration, int | float):
            log.warning("label start without end; using duration_s", extra={"run_id": key[0]})
            out.append(interval(start, start.ts + float(duration)))
        else:
            log.warning("label start without end or duration; dropped", extra={"run_id": key[0]})
    out.sort(key=lambda i: i.start)
    return out


def split_blocks(msgs: Sequence[Msg], gap_s: float) -> list[list[Msg]]:
    """Contiguous stretches of traffic (no windows are emitted across long silences)."""
    blocks: list[list[Msg]] = []
    for m in msgs:
        if not blocks or m.ts - blocks[-1][-1].ts > gap_s:
            blocks.append([])
        blocks[-1].append(m)
    return blocks


@dataclass
class _Run:
    run_id: str
    scenario_id: str
    attack_type: str
    seed: int | None
    param_set: int | None
    start: float
    end: float


def _runs(intervals: Sequence[Interval], opts: BuildOptions) -> list[_Run]:
    by_run: dict[str, list[Interval]] = defaultdict(list)
    for iv in intervals:
        by_run[iv.run_id].append(iv)
    runs = []
    for run_id, ivs in by_run.items():
        first = min(ivs, key=lambda i: i.start)
        runs.append(
            _Run(
                run_id=run_id,
                scenario_id=first.scenario_id,
                attack_type=first.attack_type,
                seed=first.seed,
                param_set=first.param_set,
                start=min(i.start for i in ivs) - opts.lead_s,
                end=max(i.end for i in ivs) + opts.tail_s,
            )
        )
    runs.sort(key=lambda r: r.start)
    return runs


class _AttackIndex:
    """Timestamps of each interval's attack packets on its target link (for fast counting)."""

    def __init__(self, msgs: Sequence[Msg], intervals: Sequence[Interval], skew: float) -> None:
        self.by_drone: dict[int, list[tuple[Interval, list[float]]]] = defaultdict(list)
        wanted: dict[tuple[int, str, int], list[Interval]] = defaultdict(list)
        for iv in intervals:
            wanted[(iv.target, *iv.attacker)].append(iv)
        times: dict[Interval, list[float]] = {iv: [] for iv in intervals}
        for m in msgs:
            for iv in wanted.get((m.drone_id, m.src_ip, m.src_port), ()):
                if iv.start - skew <= m.ts <= iv.end + skew:
                    times[iv].append(m.ts)
        for iv in intervals:
            self.by_drone[iv.target].append((iv, times[iv]))

    def label(self, drone: int, window_end: float) -> tuple[str, int]:
        best, best_n = NORMAL, 0
        lo = window_end - WINDOW_S
        for iv, ts in self.by_drone.get(drone, ()):
            if not ts or ts[-1] <= lo or ts[0] > window_end:
                continue
            n = bisect.bisect_right(ts, window_end) - bisect.bisect_right(ts, lo)
            if n > best_n:
                best, best_n = iv.attack_type, n
        return best, best_n


def build_windows(
    msgs: Sequence[Msg],
    labels: Sequence[Label],
    ctx: FeatureContext,
    opts: BuildOptions | None = None,
    train_only_spans: Sequence[tuple[float, float]] = (),
) -> pd.DataFrame:
    """Labelled windows (one row per drone link per hop) with group metadata and features.

    ``train_only_spans`` (ADR-0018) are capture-time spans of hard-case sessions: every group
    with a window ending inside one is marked ``train_only``, and the split never tests on it.
    """
    opts = opts or BuildOptions()
    spans = sorted(train_only_spans)
    span_starts = [a for a, _ in spans]

    def in_span(t: float) -> bool:
        j = bisect.bisect_right(span_starts, t) - 1
        return j >= 0 and t <= spans[j][1]

    intervals = pair_labels(labels)
    runs = _runs(intervals, opts)
    run_starts = [r.start for r in runs]
    index = _AttackIndex(msgs, intervals, opts.skew_s)

    rows: list[dict[str, Any]] = []
    for block in split_blocks(msgs, opts.block_gap_s):
        block_start = block[0].ts
        segment_start: float | None = None  # start of the current stretch outside every run
        for w in iter_windows(block, ctx):
            t = w.window_end
            i = bisect.bisect_right(run_starts, t) - 1
            run = runs[i] if i >= 0 and t <= runs[i].end else None
            if run is not None:
                segment_start = None
                group, kind = f"run-{run.run_id}", "attack_run"
                group_start = max(run.start, block_start)
            else:
                if segment_start is None:
                    segment_start = max(block_start, t - HOP_S)
                group, kind = f"normal-{segment_start:.1f}", "normal"
                group_start = segment_start
            label, n_attack = index.label(w.drone_id, t)
            row: dict[str, Any] = {
                "group": group,
                "group_kind": kind,
                "group_start": group_start,
                "run_id": run.run_id if run else None,
                "scenario_id": run.scenario_id if run else None,
                "run_attack_type": run.attack_type if run else NORMAL,
                "seed": run.seed if run else None,
                "param_set": run.param_set if run else None,
                "train_only": in_span(t),
                "drone_id": w.drone_id,
                "window_end": t,
                "n_messages": w.n_messages,
                "n_attack_msgs": n_attack,
                "label": label,
            }
            row.update(w.features)
            rows.append(row)
    frame = pd.DataFrame(rows, columns=[*META_COLUMNS, *FEATURE_NAMES])
    for col in ("seed", "param_set"):
        frame[col] = frame[col].astype("Int64")
    # A group is train-only as a whole (no group straddles two sessions: sessions are blocks).
    frame["train_only"] = frame.groupby("group")["train_only"].transform("max").astype(bool)
    frame["label"] = pd.Categorical(frame["label"], categories=CLASSES)
    return frame


def dataset_hash(frame: pd.DataFrame) -> str:
    """sha256 over the rows (stable column order) + feature list + feature version."""
    h = hashlib.sha256()
    h.update(json.dumps({"features_version": FEATURES_VERSION, "features": FEATURE_NAMES}).encode())
    cols = [c for c in (*META_COLUMNS, *FEATURE_NAMES) if c in frame.columns]
    canon = frame[cols].copy()
    canon["label"] = canon["label"].astype(str)
    h.update(pd.util.hash_pandas_object(canon, index=False).to_numpy().tobytes())
    return h.hexdigest()


def make_card(
    frame: pd.DataFrame,
    *,
    ctx: FeatureContext,
    opts: BuildOptions,
    n_messages: int,
    n_labels: int,
    source: dict[str, Any],
) -> dict[str, Any]:
    """The dataset card: what is in the data, where it came from, and its hash."""
    attack_runs = frame.loc[frame["group_kind"] == "attack_run", "run_id"].dropna().unique()
    normal_groups = frame.loc[frame["group_kind"] == "normal", "group"].unique()
    per_class = Counter(frame["label"].astype(str))
    per_seed: dict[str, dict[str, int]] = {}
    for seed, sub in frame.groupby(frame["seed"].astype("string").fillna("none")):
        per_seed[str(seed)] = {k: int(v) for k, v in Counter(sub["label"].astype(str)).items()}
    normal_only = frame[frame["group_kind"] == "normal"]
    return {
        "dataset_hash": dataset_hash(frame),
        "features_version": FEATURES_VERSION,
        "features": list(FEATURE_NAMES),
        "window_s": WINDOW_S,
        "hop_s": HOP_S,
        "n_windows": len(frame),
        "n_messages": n_messages,
        "n_labels": n_labels,
        "n_attack_runs": len(attack_runs),
        "n_normal_groups": len(normal_groups),
        "n_train_only_groups": int(frame.loc[frame["train_only"], "group"].nunique()),
        "seeds": sorted(int(s) for s in frame["seed"].dropna().unique()),
        "param_sets": sorted(int(p) for p in frame["param_set"].dropna().unique()),
        "windows_per_class": {c: int(per_class.get(c, 0)) for c in CLASSES},
        "windows_per_class_per_seed": per_seed,
        "normal_only_drone_hours": round(len(normal_only) * HOP_S / 3600, 4),
        "drones": sorted(int(d) for d in frame["drone_id"].unique()),
        "feature_context": {
            "known_sys_ids": sorted(ctx.known_sys_ids),
            "known_endpoints": sorted([list(e) for e in ctx.known_endpoints]),
        },
        "build_options": asdict(opts),
        "source": source,
    }


def build_dataset(
    msgs: Sequence[Msg],
    labels: Sequence[Label],
    ctx: FeatureContext,
    *,
    opts: BuildOptions | None = None,
    source: dict[str, Any] | None = None,
    train_only_spans: Sequence[tuple[float, float]] = (),
) -> Dataset:
    opts = opts or BuildOptions()
    frame = build_windows(msgs, labels, ctx, opts, train_only_spans)
    card = make_card(
        frame,
        ctx=ctx,
        opts=opts,
        n_messages=len(msgs),
        n_labels=len(labels),
        source=source or {},
    )
    return Dataset(frame, card)


def card_path(path: str | Path) -> Path:
    p = Path(path)
    return p.with_name(p.stem + ".card.json")


def save_dataset(ds: Dataset, path: str | Path) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    ds.frame.to_parquet(p, index=False)
    card_path(p).write_text(json.dumps(ds.card, indent=2) + "\n", encoding="utf-8")


def load_dataset(path: str | Path) -> Dataset:
    p = Path(path)
    frame = pd.read_parquet(p)
    frame["label"] = pd.Categorical(frame["label"].astype(str), categories=CLASSES)
    if "train_only" not in frame.columns:  # datasets built before ADR-0018
        frame.insert(META_COLUMNS.index("train_only"), "train_only", False)
    card = json.loads(card_path(p).read_text(encoding="utf-8")) if card_path(p).exists() else {}
    return Dataset(frame, card)


def card_markdown(card: dict[str, Any]) -> str:
    """Human-readable dataset card (docs/dataset_card.md)."""
    src = card.get("source", {})
    synthetic = src.get("synthetic", False)
    lines = [
        "# Dataset card",
        "",
        "Generated by `python -m ml build-dataset`; do not edit by hand.",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Dataset hash | `{card['dataset_hash']}` |",
        f"| Source | {'**synthetic** (ADR-0004)' if synthetic else 'recorded traffic'}"
        f" - {src.get('kind', '?')} |",
        f"| Features | {len(card['features'])} (version {card['features_version']}), "
        f"window {card['window_s']} s, hop {card['hop_s']} s |",
        f"| Windows | {card['n_windows']:,} from {card['n_messages']:,} messages |",
        f"| Attack runs | {card['n_attack_runs']} (seeds {card['seeds']}, "
        f"parameter sets {card['param_sets']}) |",
        f"| Normal-only groups | {card['n_normal_groups']} "
        f"({card['normal_only_drone_hours']} drone-hours) |",
        f"| Training-only hard-case groups (ADR-0018) | {card.get('n_train_only_groups', 0)} |",
        f"| Drones | {card['drones']} |",
        "",
        "## Windows per class",
        "",
        "| Class | Windows |",
        "|---|---:|",
    ]
    lines += [f"| {c} | {n:,} |" for c, n in card["windows_per_class"].items()]
    files = src.get("files", {})
    if files:
        lines += ["", "## Source files", "", "| File | sha256 |", "|---|---|"]
        lines += [f"| `{name}` | `{sha}` |" for name, sha in files.items()]
    lines += [
        "",
        "Labelling: a window carries an attack class only if it contains a packet from that "
        "attack's endpoint during its labelled interval (FR-15); see `ml/ml/dataset.py`.",
        "",
    ]
    return "\n".join(lines)


def class_weights(labels: Sequence[str] | np.ndarray) -> dict[str, float]:
    """Balanced weights n / (k * n_c) for the classes present (used against class imbalance)."""
    counts = Counter(labels)
    k, n = len(counts), sum(counts.values())
    return {c: n / (k * cnt) for c, cnt in counts.items() if cnt > 0 and not math.isnan(cnt)}
