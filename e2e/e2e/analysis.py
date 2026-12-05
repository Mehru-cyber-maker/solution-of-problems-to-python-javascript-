"""Pure analysis of what the harness recorded (no I/O; unit-tested in ``e2e/tests``).

**Attribution.** An alert belongs to an attack run when it was published during the run (from its
label ``start`` to ``end`` + the quiet gap) and at least one of its evidence messages came from
that run's attacker UDP port. Every run has its own port, so this is unambiguous and never trusts
the alert's own ``attack_type``. Alerts whose evidence matches no attacker are *unattributed*:
alarms on legitimate traffic.

**Latency** (NFR-1, CLAUDE.md "Latency budget") is measured on the wall clock of the one host:
from the label ``start`` (written immediately before the first attack packet) to

- ``first_any``: the first alert of any type is on ``mav:alerts`` (Redis entry-ID time);
- ``first_correct``: the first alert of the run's own attack type is on ``mav:alerts``;
- ``first_ml``: the first *model* alert (XGBoost / Isolation Forest, not a fast-path rule);
- ``ws``: the first correct-type alert reaches the monitoring WebSocket client.

``first_correct_signal`` measures the same alert from the label's ``first_malicious_ts`` instead
(ADR-0017): when the attack's signal begins, e.g. a replay's first repeated frame. Before it, a
replay's frames are fresh and nothing can tell them from a new command. For every other attack it
equals the start. Labels without the field fall back to the start.
"""

from __future__ import annotations

import itertools
import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

RULE_PREFIX = "rule-"


def percentile(values: Sequence[float], q: float) -> float | None:
    """Linear interpolation between closest ranks (numpy's default); None for no data."""
    if not values:
        return None
    xs = sorted(values)
    pos = (len(xs) - 1) * q / 100
    lo, hi = math.floor(pos), math.ceil(pos)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def pcts(values: Sequence[float]) -> dict[str, float | None]:
    return {
        "n": len(values),  # type: ignore[dict-item]
        "p50": percentile(values, 50),
        "p95": percentile(values, 95),
        "p99": percentile(values, 99),
        "max": max(values) if values else None,
    }


@dataclass(frozen=True)
class AlertSeen:
    """One alert at its first publication on ``mav:alerts``."""

    alert_id: str
    published: float
    ts: float
    drone_id: int
    attack_type: str
    model_version: str
    evidence_ports: frozenset[int]

    @property
    def is_rule(self) -> bool:
        return self.model_version.startswith(RULE_PREFIX)


@dataclass(frozen=True)
class RunWindow:
    index: int
    attack_type: str
    attacker_port: int
    start: float  # label start
    end: float  # label end
    first_malicious: float | None = None  # label first_malicious_ts (ADR-0017); None = start


@dataclass
class RunResult:
    index: int
    attack_type: str
    detected_any: bool = False
    detected_correct: bool = False
    detected_ml: bool = False
    first_any_ms: float | None = None
    first_correct_ms: float | None = None
    first_correct_signal_ms: float | None = None  # from first_malicious_ts (ADR-0017)
    first_ml_ms: float | None = None
    ws_ms: float | None = None
    first_type: str | None = None
    alert_ids: list[str] = field(default_factory=list)
    types_seen: list[str] = field(default_factory=list)


def first_publications(entries: Iterable[tuple[str, float, Any]]) -> dict[str, tuple[float, Any]]:
    """(alert_id, published, payload) in stream order -> the first publication of each alert."""
    out: dict[str, tuple[float, Any]] = {}
    for alert_id, published, payload in entries:
        out.setdefault(alert_id, (published, payload))
    return out


def attribute(
    alerts: Sequence[AlertSeen], runs: Sequence[RunWindow], gap_s: float
) -> tuple[dict[int, list[AlertSeen]], list[AlertSeen]]:
    """Alerts per run index, and alerts that match no run (alarms on legitimate traffic).

    An endpoint can be used by more than one window (a run, then the probe that checks its block):
    the alert goes to the latest window that had started when it was published.
    """
    by_port: dict[int, list[RunWindow]] = defaultdict(list)
    for r in runs:
        by_port[r.attacker_port].append(r)
    per_run: dict[int, list[AlertSeen]] = defaultdict(list)
    unattributed: list[AlertSeen] = []
    for a in sorted(alerts, key=lambda x: x.published):
        candidates = [
            r
            for port in a.evidence_ports
            for r in by_port.get(port, ())
            if r.start - 0.5 <= a.published <= r.end + gap_s + 5.0
        ]
        if not candidates:
            unattributed.append(a)
        else:
            per_run[max(candidates, key=lambda r: r.start).index].append(a)
    return per_run, unattributed


def run_result(
    run: RunWindow, alerts: Sequence[AlertSeen], ws_first: Mapping[str, float]
) -> RunResult:
    res = RunResult(run.index, run.attack_type)
    ordered = sorted(alerts, key=lambda a: a.published)
    res.alert_ids = [a.alert_id for a in ordered]
    res.types_seen = sorted({a.attack_type for a in ordered})
    if not ordered:
        return res
    ms = lambda t: (t - run.start) * 1000  # noqa: E731
    first = ordered[0]
    res.detected_any, res.first_any_ms, res.first_type = (
        True,
        ms(first.published),
        first.attack_type,
    )
    correct = [a for a in ordered if a.attack_type == run.attack_type]
    if correct:
        res.detected_correct = True
        res.first_correct_ms = ms(correct[0].published)
        signal = run.first_malicious if run.first_malicious is not None else run.start
        res.first_correct_signal_ms = (correct[0].published - signal) * 1000
        arrivals = [ws_first[a.alert_id] for a in correct if a.alert_id in ws_first]
        if arrivals:
            res.ws_ms = ms(min(arrivals))
    ml = [a for a in ordered if not a.is_rule and a.attack_type == run.attack_type]
    if ml:
        res.detected_ml, res.first_ml_ms = True, ms(ml[0].published)
    return res


def summarize_type(results: Sequence[RunResult]) -> dict[str, Any]:
    n = len(results)

    def vals(attr: str) -> list[float]:
        return [v for r in results if (v := getattr(r, attr)) is not None]

    return {
        "runs": n,
        "detected": sum(r.detected_correct for r in results),
        "detection_rate": (sum(r.detected_correct for r in results) / n) if n else None,
        "any_alert_rate": (sum(r.detected_any for r in results) / n) if n else None,
        "ml_detection_rate": (sum(r.detected_ml for r in results) / n) if n else None,
        "first_any_ms": pcts(vals("first_any_ms")),
        "first_correct_ms": pcts(vals("first_correct_ms")),
        "first_correct_signal_ms": pcts(vals("first_correct_signal_ms")),
        "first_ml_ms": pcts(vals("first_ml_ms")),
        "ws_ms": pcts(vals("ws_ms")),
        "missed": [r.index for r in results if not r.detected_correct],
        "wrong_first_type": sorted(
            {r.first_type for r in results if r.first_type and r.first_type != r.attack_type}
        ),
    }


def summarize(results: Sequence[RunResult]) -> dict[str, Any]:
    by_type: dict[str, list[RunResult]] = defaultdict(list)
    for r in results:
        by_type[r.attack_type].append(r)
    overall = summarize_type(results)
    return {"overall": overall, "per_type": {t: summarize_type(rs) for t, rs in by_type.items()}}


def false_alarms_per_hour(
    alerts: Sequence[AlertSeen], spans: Sequence[tuple[float, float]]
) -> dict[str, Any]:
    """Alerts published while only legitimate traffic flowed, per hour of that traffic."""
    seconds = sum(max(0.0, e - s) for s, e in spans)
    hits = [a for a in alerts if any(s <= a.published <= e for s, e in spans)]
    hours = seconds / 3600
    return {
        "normal_s": seconds,
        "alerts": len(hits),
        "per_hour": (len(hits) / hours) if hours > 0 else None,
        "examples": [
            {"alert_id": a.alert_id, "attack_type": a.attack_type, "model": a.model_version}
            for a in hits[:10]
        ],
    }


def stream_integrity(
    db_ids: Sequence[str], stream_ids: Sequence[str]
) -> dict[str, int | list[str]]:
    """Messages on ``mav:messages`` vs. rows persisted for them (NFR-10: none lost, none twice).

    ``db_ids`` may cover a wider time range than ``stream_ids``; only IDs on the stream count.
    """
    stream_set = set(stream_ids)
    stored = [i for i in db_ids if i in stream_set]
    stored_set = set(stored)
    missing = sorted(stream_set - stored_set)
    return {
        "stream": len(stream_set),
        "db": len(stored),
        "missing": len(missing),
        "duplicates": len(stored) - len(stored_set),
        "missing_examples": missing[:5],
    }


def frame_intervals_ms(arrivals: Sequence[float]) -> list[float]:
    return [(b - a) * 1000 for a, b in itertools.pairwise(arrivals)]


def parse_prometheus(text: str) -> dict[str, float]:
    """``name{labels} value`` lines -> {"name{labels}": value} (comments skipped)."""
    out: dict[str, float] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, _, value = line.rpartition(" ")
        try:
            out[key] = float(value)
        except ValueError:
            continue
    return out
