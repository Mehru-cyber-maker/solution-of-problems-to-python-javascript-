"""Evaluation on held-out runs only (FR-17, FR-18, M-1..M-6).

Compared on the same test windows:

* **baseline** - fixed physical/protocol rules on the window features (ml.rules.baseline_predict);
* **iforest** - Isolation Forest alone (binary: anomalous or not);
* **xgb** - calibrated XGBoost alone (alert when 1 - P(normal) >= threshold);
* **policy** - what the inference service runs: XGBoost, else Isolation Forest (ml.bundle.decide);
* **fast-path rules** - per-message rules (FR-24), evaluated per run (detection rate, latency).

Window-level metrics: confusion matrix, per-class precision/recall/F1, one-vs-rest ROC-AUC (from the
calibrated probabilities), macro-F1. Operational metrics: false-alarm *episodes* per hour of
held-out normal flight (alerted windows of one drone and type within the 10 s dedup window count
once, as the inference service would publish one alert), with a 95 % Poisson upper bound; and
detection latency per held-out run, from the label ``start`` to the end of the first alerted window
on the target link (window-closing time; per-window compute time is measured by the bench).
Experiments: train without one parameter set and test on it (generalisation), and train without one
attack type and test on it (the Isolation Forest's job).
"""

from __future__ import annotations

import math
import shutil
import subprocess
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import chi2
from sklearn.metrics import (
    confusion_matrix,
    log_loss,
    precision_recall_fscore_support,
    roc_auc_score,
    roc_curve,
)

from dronenet_common import Label
from dronenet_common.features import FEATURE_NAMES
from ml.bundle import NORMAL_INDEX, ModelBundle, attack_class, decide
from ml.dataset import CLASSES, Dataset, Interval, pair_labels
from ml.explain import Explainer, plot_global
from ml.io import Msg
from ml.rules import BaselineThresholds, FastPathRules, RuleHit, baseline_predict
from ml.split import Split, generalisation_split, run_level_split
from ml.train import TrainOptions, train

GIT = shutil.which("git")
SAFETY_CRITICAL = ("command_injection", "param_tampering", "mission_tampering")
ATTACKS = tuple(c for c in CLASSES if c != "normal")


@dataclass
class Scored:
    """Model outputs on a set of windows."""

    proba: np.ndarray
    anomaly: np.ndarray
    policy: np.ndarray  # predicted class index (NORMAL_INDEX = no alert)
    source: np.ndarray  # "xgb" | "iforest" | ""
    xgb: np.ndarray
    iforest_flag: np.ndarray
    baseline: np.ndarray


def score_windows(
    bundle: ModelBundle,
    frame: pd.DataFrame,
    *,
    min_messages: int = 1,
    baseline_th: BaselineThresholds | None = None,
) -> Scored:
    x = frame[list(FEATURE_NAMES)].to_numpy(dtype=np.float64)
    proba, anomaly = bundle.predict(x)
    th = bundle.thresholds
    active = (frame["n_messages"] >= min_messages).to_numpy()  # silent windows are not scored
    policy = np.full(len(x), NORMAL_INDEX)
    source = np.full(len(x), "", dtype=object)
    for i in np.flatnonzero(active):
        d = decide(proba[i], anomaly[i], th)
        if d is not None:
            policy[i], source[i] = d.class_index, d.source
    attack_p = 1.0 - proba[:, NORMAL_INDEX]
    cls = np.array([attack_class(p) for p in proba]) if len(proba) else np.array([], int)
    xgb = np.where(active & (attack_p >= th["xgb"]), cls, NORMAL_INDEX)
    feats = frame[list(FEATURE_NAMES)].to_dict("records")
    base = np.array([CLASSES.index(baseline_predict(f, baseline_th).value) for f in feats])
    base = np.where(active, base, NORMAL_INDEX)
    return Scored(proba, anomaly, policy, source, xgb, active & (anomaly >= th["iforest"]), base)


def class_report(
    y: np.ndarray, pred: np.ndarray, proba: np.ndarray | None = None
) -> dict[str, Any]:
    labels = list(range(len(CLASSES)))
    p, r, f, s = precision_recall_fscore_support(y, pred, labels=labels, zero_division=0)
    per_class: dict[str, dict[str, float | None]] = {}
    for i, c in enumerate(CLASSES):
        auc = None
        if proba is not None and 0 < (y == i).sum() < len(y):
            auc = float(roc_auc_score(y == i, proba[:, i]))
        per_class[c] = {
            "precision": float(p[i]),
            "recall": float(r[i]),
            "f1": float(f[i]),
            "support": int(s[i]),
            "roc_auc": auc,
        }
    present = [i for i in labels if s[i] > 0]
    is_attack = y != NORMAL_INDEX
    flagged = pred != NORMAL_INDEX
    return {
        "macro_f1": float(np.mean([f[i] for i in present])) if present else 0.0,
        "accuracy": float((y == pred).mean()) if len(y) else 0.0,
        "attack_detection": {  # binary view: any alert vs. no alert
            "recall": float(flagged[is_attack].mean()) if is_attack.any() else None,
            "false_positive_rate": (
                float(flagged[~is_attack].mean()) if (~is_attack).any() else None
            ),
        },
        "per_class": per_class,
        "confusion_matrix": confusion_matrix(y, pred, labels=labels).tolist(),
    }


def binary_report(y: np.ndarray, flagged: np.ndarray, score: np.ndarray) -> dict[str, Any]:
    is_attack = y != NORMAL_INDEX
    p, r, f, _ = precision_recall_fscore_support(
        is_attack, flagged, average="binary", zero_division=0
    )
    auc = float(roc_auc_score(is_attack, score)) if 0 < is_attack.sum() < len(y) else None
    return {
        "precision": float(p),
        "recall": float(r),
        "f1": float(f),
        "roc_auc": auc,
        "recall_per_class": {
            c: float(flagged[y == i].mean())
            for i, c in enumerate(CLASSES)
            if c != "normal" and (y == i).any()
        },
    }


def poisson_upper(k: int, exposure: float, conf: float = 0.95) -> float:
    """One-sided upper confidence bound for a Poisson rate with k events in ``exposure``."""
    if exposure <= 0:
        return math.inf
    return float(chi2.ppf(conf, 2 * (k + 1)) / 2 / exposure)


def false_alarms(
    frame: pd.DataFrame, pred: np.ndarray, *, dedup_s: float = 10.0, hop_s: float = 0.1
) -> dict[str, Any]:
    """False-alarm episodes on normal-flight groups, per drone-hour."""
    normal = (frame["group_kind"] == "normal").to_numpy()
    sub = frame.loc[normal, ["drone_id", "window_end"]].assign(pred=pred[normal])
    hours = len(sub) * hop_s / 3600
    episodes = 0
    by_type: dict[str, int] = {}
    alerted = sub[sub["pred"] != NORMAL_INDEX].sort_values("window_end")
    for (_drone, cls), g in alerted.groupby(["drone_id", "pred"]):
        t = g["window_end"].to_numpy()
        n = int(1 + (np.diff(t) > dedup_s).sum()) if len(t) else 0
        episodes += n
        by_type[CLASSES[int(cls)]] = by_type.get(CLASSES[int(cls)], 0) + n
    return {
        "normal_drone_hours": round(hours, 3),
        "alerted_windows": len(alerted),
        "episodes": episodes,
        "per_hour": round(episodes / hours, 3) if hours else None,
        "per_hour_upper95": round(poisson_upper(episodes, hours), 3) if hours else None,
        "episodes_by_type": by_type,
    }


def _pct(values: Sequence[float], q: float) -> float | None:
    return round(float(np.percentile(values, q)) * 1000, 1) if len(values) else None


def latency_summary(lat_s: Sequence[float], n_runs: int) -> dict[str, Any]:
    return {
        "runs": n_runs,
        "detected": len(lat_s),
        "detection_rate": round(len(lat_s) / n_runs, 3) if n_runs else None,
        "p50_ms": _pct(lat_s, 50),
        "p95_ms": _pct(lat_s, 95),
        "p99_ms": _pct(lat_s, 99),
        "max_ms": _pct(lat_s, 100),
    }


def run_intervals(labels: Sequence[Label], run_ids: set[str]) -> list[Interval]:
    return [iv for iv in pair_labels(labels) if iv.run_id in run_ids]


def window_latencies(
    frame: pd.DataFrame, pred: np.ndarray, intervals: Sequence[Interval], *, typed: bool
) -> dict[str, list[float]]:
    """Per interval: time from label start to the first alerted window on the target link."""
    out: dict[str, list[float]] = {}
    drone = frame["drone_id"].to_numpy()
    end = frame["window_end"].to_numpy()
    for iv in intervals:
        m = (
            (drone == iv.target)
            & (end >= iv.start)
            & (end <= iv.end + 1.0)
            & (pred != NORMAL_INDEX)
        )
        if typed:
            m &= pred == CLASSES.index(iv.attack_type)
        hits = end[m]
        out.setdefault(iv.attack_type, [])
        if len(hits):
            out[iv.attack_type].append(float(hits.min() - iv.start))
    return out


def fast_path_hits(msgs: Sequence[Msg], ctx: dict[str, frozenset[Any]]) -> list[RuleHit]:
    rules = FastPathRules(ctx["known_sys_ids"], ctx["known_endpoints"], ctx["drone_sys_ids"])
    return [h for m in msgs for h in rules.check(m)]


def _hits_for(hits: Sequence[RuleHit], iv: Interval) -> list[RuleHit]:
    return [
        h
        for h in hits
        if h.drone_id == iv.target
        and h.endpoint == iv.attacker
        and iv.start - 0.5 <= h.ts <= iv.end + 0.5
    ]


def replay_signal_starts(msgs: Sequence[Msg], intervals: Sequence[Interval]) -> dict[str, float]:
    """run_id -> capture time of a replay run's first repeated attacker frame (ADR-0017).

    Until a frame repeats, a replay's "captured" frames are indistinguishable from new commands, so
    a replay's signal starts there, not at its label ``start``. Read from the recorded traffic.
    """
    wanted = {(iv.target, *iv.attacker): iv for iv in intervals if iv.attack_type == "replay"}
    seen: dict[str, set[str]] = {}
    out: dict[str, float] = {}
    for m in msgs:
        iv = wanted.get((m.drone_id, m.src_ip, m.src_port))
        if iv is None or iv.run_id in out or m.raw_hex is None:
            continue
        if not iv.start - 0.5 <= m.ts <= iv.end + 0.5:
            continue
        frames = seen.setdefault(iv.run_id, set())
        if m.raw_hex in frames:
            out[iv.run_id] = m.ts
        frames.add(m.raw_hex)
    return out


def fast_path_eval(
    hits: Sequence[RuleHit],
    intervals: Sequence[Interval],
    normal_spans: Sequence[tuple[int, float, float]],
    signal_starts: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    lat: dict[str, list[float]] = {}
    typed: dict[str, list[float]] = {}
    by_rule: dict[str, list[float]] = {}
    # rule (d) measured from the replay's first repeated frame as well (ADR-0017)
    from_signal: list[float] = []
    for iv in intervals:
        mine = _hits_for(hits, iv)
        for rule in sorted({h.rule for h in mine}):
            first = min(h.ts for h in mine if h.rule == rule)
            by_rule.setdefault(rule, []).append(max(0.0, first - iv.start))
            signal = (signal_starts or {}).get(iv.run_id)
            if rule == "replayed_command" and signal is not None:
                from_signal.append(max(0.0, first - signal))
        lat.setdefault(iv.attack_type, [])
        typed.setdefault(iv.attack_type, [])
        if mine:
            lat[iv.attack_type].append(max(0.0, min(h.ts for h in mine) - iv.start))
        right = [h for h in mine if h.attack_type.value == iv.attack_type]
        if right:
            typed[iv.attack_type].append(max(0.0, min(h.ts for h in right) - iv.start))
    false_hits = [
        h for h in hits if any(d == h.drone_id and a <= h.ts <= b for d, a, b in normal_spans)
    ]
    hours = sum(b - a for _, a, b in normal_spans) / 3600
    return {
        "per_type": {t: latency_summary(v, _n(intervals, t)) for t, v in lat.items()},
        "typed_per_type": {t: latency_summary(v, _n(intervals, t)) for t, v in typed.items()},
        "all": latency_summary([x for v in lat.values() for x in v], len(intervals)),
        # runs = the runs each rule fired on (a rule only applies to some attack types)
        "per_rule": {r: latency_summary(v, len(v)) for r, v in sorted(by_rule.items())},
        "replayed_command_from_signal": (
            latency_summary(from_signal, len(from_signal)) if from_signal else None
        ),
        "false_alarms": {
            "normal_drone_hours": round(hours, 3),
            "alerts": len(false_hits),
            "per_hour": round(len(false_hits) / hours, 3) if hours else None,
            "per_hour_upper95": (
                round(poisson_upper(len(false_hits), hours), 3) if hours else None
            ),
        },
    }


def _n(intervals: Sequence[Interval], atype: str) -> int:
    return sum(1 for iv in intervals if iv.attack_type == atype)


def normal_spans(
    frame: pd.DataFrame, mask: np.ndarray, window_s: float = 1.0
) -> list[tuple[int, float, float]]:
    """(drone, start, end) time spans covered by the masked normal-group windows."""
    sub = frame.loc[mask & (frame["group_kind"] == "normal").to_numpy()]
    spans = []
    for (drone, _g), g in sub.groupby(["drone_id", "group"]):
        spans.append(
            (
                int(drone),
                float(g["window_end"].min() - window_s),
                float(g["window_end"].max()),
            )
        )
    return spans


def calibration_report(y: np.ndarray, bundle: ModelBundle, x: np.ndarray) -> dict[str, Any]:
    raw = bundle.classifier.predict_proba(x, calibrated=False)
    cal = bundle.classifier.predict_proba(x, calibrated=True)
    labels = list(range(len(CLASSES)))
    out = {}
    for name, p in (("raw", raw), ("calibrated", cal)):
        p = np.clip(p, 1e-12, 1.0)
        p = p / p.sum(axis=1, keepdims=True)
        conf = p.max(axis=1)
        correct = p.argmax(axis=1) == y
        bins = np.linspace(0, 1, 11)
        ece = 0.0
        for lo, hi in pairwise(bins):
            m = (conf > lo) & (conf <= hi)
            if m.any():
                ece += m.mean() * abs(correct[m].mean() - conf[m].mean())
        out[name] = {
            "log_loss": float(log_loss(y, p, labels=labels)),
            "ece": float(ece),
        }
    return out


def experiment_param_holdout(ds: Dataset, opts: TrainOptions) -> dict[str, Any]:
    f = ds.frame
    out: dict[str, Any] = {}
    psets = sorted(int(p) for p in f["param_set"].dropna().unique())
    if len(psets) < 2:
        return {"skipped": "needs at least two parameter sets"}
    for pset in psets:
        split = generalisation_split(f, holdout_param_set=pset)
        b = train(ds, split, opts)
        sub = f.loc[split.test]
        sc = score_windows(b, sub)
        y = np.array([CLASSES.index(str(v)) for v in sub["label"]])
        rep = class_report(y, sc.policy, sc.proba)
        out[f"param_set_{pset}"] = {
            "macro_f1": round(rep["macro_f1"], 4),
            "attack_recall": rep["attack_detection"]["recall"],
            "false_positive_rate": rep["attack_detection"]["false_positive_rate"],
            "recall_per_class": {c: round(v["recall"], 3) for c, v in rep["per_class"].items()},
        }
    return out


def experiment_leave_one_type_out(ds: Dataset, split: Split, opts: TrainOptions) -> dict[str, Any]:
    f = ds.frame
    labels = f["label"].astype(str).to_numpy()
    out: dict[str, Any] = {}
    test = f.loc[split.test]
    for atype in ATTACKS:
        keep = (labels != atype) & (f["run_attack_type"].astype(str).to_numpy() != atype)
        b = train(
            ds,
            Split(fit=split.fit & keep, calib=split.calib & keep, test=split.test),
            opts,
        )
        target = (test["label"].astype(str) == atype).to_numpy()
        if not target.any():
            continue
        sc = score_windows(b, test.loc[target])
        flagged = sc.policy != NORMAL_INDEX
        normal = test.loc[(test["group_kind"] == "normal").to_numpy()]
        sn = score_windows(b, normal)
        out[atype] = {
            "windows": int(target.sum()),
            "detected_any": round(float(flagged.mean()), 3),
            "detected_by_xgb_as_other_attack": round(float((sc.source == "xgb").mean()), 3),
            "detected_by_iforest": round(float((sc.source == "iforest").mean()), 3),
            "normal_fpr": round(float((sn.policy != NORMAL_INDEX).mean()), 5),
        }
    return out


def git_commit(root: Path) -> str:
    if GIT is None:
        return "unknown"
    try:
        sha = subprocess.run(  # noqa: S603 - fixed git binary and arguments
            [GIT, "rev-parse", "--short=12", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        dirty = subprocess.run(  # noqa: S603 - fixed git binary and arguments
            [GIT, "status", "--porcelain", "--untracked-files=no"],
            cwd=root,
            capture_output=True,
            text=True,
        ).stdout.strip()
        return sha + ("-dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def plot_roc(y: np.ndarray, proba: np.ndarray, title: str, path: Path) -> Path:
    """One-vs-rest ROC per class as small multiples (nine classes: one panel each, one colour)."""
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(3, 3, figsize=(9, 9), sharex=True, sharey=True)
    for i, (c, ax) in enumerate(zip(CLASSES, axes.flat, strict=False)):
        pos = y == i
        ax.plot([0, 1], [0, 1], color="#c4c4c4", linewidth=1, linestyle=(0, (4, 3)))
        if 0 < pos.sum() < len(y):
            fpr, tpr, _ = roc_curve(pos, proba[:, i])
            auc = float(roc_auc_score(pos, proba[:, i]))
            ax.plot(fpr, tpr, color="#257de0", linewidth=2)
            ax.set_title(f"{c}\nAUC {auc:.4f}", fontsize=9, color="#191919")
        else:
            ax.set_title(f"{c}\n(no positives)", fontsize=9, color="#666666")
        ax.set_xscale("symlog", linthresh=1e-3)
        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1.02)
        ax.grid(color="#e6e6e6", linewidth=0.8)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        ax.tick_params(labelsize=7, colors="#666666")
    for ax in axes[-1]:
        ax.set_xlabel("false positive rate (symlog)", fontsize=8, color="#666666")
    for ax in axes[:, 0]:
        ax.set_ylabel("true positive rate", fontsize=8, color="#666666")
    fig.suptitle(title, fontsize=11, color="#191919", x=0.01, ha="left")
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


def plot_confusion(cm: list[list[int]], title: str, path: Path) -> Path:
    import matplotlib.pyplot as plt

    a = np.array(cm, dtype=float)
    norm = a / np.maximum(a.sum(axis=1, keepdims=True), 1)
    fig, ax = plt.subplots(figsize=(7.5, 6.5))
    im = ax.imshow(norm, cmap="Blues", vmin=0, vmax=1)
    short = [c.replace("_tampering", "_t").replace("command_injection", "cmd_inj") for c in CLASSES]
    ax.set_xticks(range(len(CLASSES)), short, rotation=45, ha="right", fontsize=8)
    ax.set_yticks(range(len(CLASSES)), short, fontsize=8)
    for i in range(len(CLASSES)):
        for j in range(len(CLASSES)):
            if a[i, j]:
                ax.text(
                    j,
                    i,
                    f"{int(a[i, j])}",
                    ha="center",
                    va="center",
                    fontsize=6,
                    color="white" if norm[i, j] > 0.5 else "black",
                )
    ax.set_xlabel("predicted")
    ax.set_ylabel("true")
    ax.set_title(title)
    fig.colorbar(im, ax=ax, fraction=0.046, label="row-normalised")
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


def evaluate(
    ds: Dataset,
    bundle: ModelBundle,
    labels: Sequence[Label],
    *,
    msgs: Sequence[Msg] | None = None,
    split: Split | None = None,
    fast_path_ctx: dict[str, frozenset[Any]] | None = None,
    figures: Path | None = None,
    experiments: bool = True,
    exp_opts: TrainOptions | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    f = ds.frame
    split = split or run_level_split(f)
    test = f.loc[split.test].reset_index(drop=True)
    y = np.array([CLASSES.index(str(v)) for v in test["label"]])
    sc = score_windows(bundle, test)

    test_runs = set(test["run_id"].dropna().unique())
    intervals = run_intervals(labels, test_runs)
    res: dict[str, Any] = {
        "model_version": bundle.model_version,
        "iforest_version": bundle.iforest_version,
        "mlflow_run_id": bundle.mlflow_run_id,
        "dataset_hash": ds.card.get("dataset_hash"),
        "synthetic": bundle.synthetic,
        "commit": git_commit(root or Path.cwd()),
        "thresholds": bundle.thresholds,
        "split": split.info,
        "test_set": {
            "windows": len(test),
            "attack_runs": len(test_runs),
            "seeds": sorted(int(s) for s in test["seed"].dropna().unique()),
            "normal_drone_hours": round(
                int((test["group_kind"] == "normal").sum()) * 0.1 / 3600, 3
            ),
            "windows_per_class": {c: int((y == i).sum()) for i, c in enumerate(CLASSES)},
        },
        "methods": {
            "baseline": class_report(y, sc.baseline),
            "xgb": class_report(y, sc.xgb, sc.proba),
            "policy": class_report(y, sc.policy, sc.proba),
        },
        "iforest": binary_report(y, sc.iforest_flag, sc.anomaly),
        "policy_sources": {s: int((sc.source == s).sum()) for s in ("xgb", "iforest")},
        "false_alarms": {
            "baseline": false_alarms(test, sc.baseline),
            "iforest": false_alarms(test, np.where(sc.iforest_flag, 1, NORMAL_INDEX)),
            "xgb": false_alarms(test, sc.xgb),
            "policy": false_alarms(test, sc.policy),
        },
        "latency_ms": {},
        "calibration": calibration_report(
            y, bundle, test[list(FEATURE_NAMES)].to_numpy(np.float64)
        ),
    }
    for name, pred in (("baseline", sc.baseline), ("policy", sc.policy)):
        any_ = window_latencies(test, pred, intervals, typed=False)
        typed = window_latencies(test, pred, intervals, typed=True)
        res["latency_ms"][name] = {
            "any_alert": latency_summary([v for vs in any_.values() for v in vs], len(intervals)),
            "correct_type": latency_summary(
                [v for vs in typed.values() for v in vs], len(intervals)
            ),
            "per_type": {t: latency_summary(v, _n(intervals, t)) for t, v in any_.items()},
        }
    if msgs is not None and fast_path_ctx is not None:
        hits = fast_path_hits(msgs, fast_path_ctx)
        res["fast_path"] = fast_path_eval(
            hits,
            intervals,
            normal_spans(f, split.test),
            replay_signal_starts(msgs, intervals),
        )
        # deployed system = fast path OR window models, whichever alerts first
        drone = test["drone_id"].to_numpy()
        end = test["window_end"].to_numpy()
        combined = []
        for iv in intervals:
            cands = [h.ts - iv.start for h in _hits_for(hits, iv)]
            m = (
                (drone == iv.target)
                & (end >= iv.start)
                & (end <= iv.end + 1.0)
                & (sc.policy != NORMAL_INDEX)
            )
            if m.any():
                cands.append(float(end[m].min() - iv.start))
            if cands:
                combined.append(max(0.0, min(cands)))
        res["latency_ms"]["combined"] = {"any_alert": latency_summary(combined, len(intervals))}

    explainer = Explainer(bundle)
    sample = test[list(FEATURE_NAMES)].to_numpy(np.float64)
    attack_rows = np.flatnonzero(y != NORMAL_INDEX)
    rng = np.random.default_rng(0)
    normal_rows = rng.choice(
        np.flatnonzero(y == NORMAL_INDEX),
        size=min(2000, int((y == NORMAL_INDEX).sum())),
        replace=False,
    )
    gi = explainer.global_importance(sample[np.concatenate([attack_rows, normal_rows])])
    res["shap_global"] = {
        c: dict(sorted(v.items(), key=lambda kv: -kv[1])[:5]) for c, v in gi.items()
    }
    if figures is not None:
        figures.mkdir(parents=True, exist_ok=True)
        res["figures"] = {
            "confusion_policy": str(
                plot_confusion(
                    res["methods"]["policy"]["confusion_matrix"],
                    "Sentinel policy (XGBoost + IsoForest), held-out runs",
                    figures / "confusion_policy.png",
                )
            ),
            "confusion_baseline": str(
                plot_confusion(
                    res["methods"]["baseline"]["confusion_matrix"],
                    "Rule baseline, held-out runs",
                    figures / "confusion_baseline.png",
                )
            ),
            "shap_global": str(plot_global(gi, figures / "shap_global.png")),
            "roc_xgb": str(
                plot_roc(
                    y,
                    sc.proba,
                    "XGBoost one-vs-rest ROC (calibrated probabilities), held-out runs",
                    figures / "roc_xgb.png",
                )
            ),
        }
    if experiments:
        opts = exp_opts or TrainOptions(**bundle.params)
        res["experiments"] = {
            "param_set_holdout": experiment_param_holdout(ds, opts),
            "leave_one_type_out": experiment_leave_one_type_out(ds, split, opts),
        }
    res["eval_seconds"] = round(time.perf_counter() - t0, 1)
    return res


def summary_metrics(res: dict[str, Any]) -> dict[str, float]:
    """Flat headline metrics (for MLflow)."""
    pol, base = res["methods"]["policy"], res["methods"]["baseline"]
    out = {
        "test.policy.macro_f1": pol["macro_f1"],
        "test.xgb.macro_f1": res["methods"]["xgb"]["macro_f1"],
        "test.baseline.macro_f1": base["macro_f1"],
        "test.iforest.f1": res["iforest"]["f1"],
        "test.policy.false_alarms_per_hour": res["false_alarms"]["policy"]["per_hour"] or 0.0,
        "test.baseline.false_alarms_per_hour": res["false_alarms"]["baseline"]["per_hour"] or 0.0,
    }
    for c in CLASSES:
        out[f"test.policy.f1.{c}"] = pol["per_class"][c]["f1"]
        out[f"test.policy.recall.{c}"] = pol["per_class"][c]["recall"]
    lat = res["latency_ms"]["policy"]["any_alert"]
    if lat["p95_ms"] is not None:
        out["test.policy.latency_p95_ms"] = lat["p95_ms"]
    if (
        "combined" in res["latency_ms"]
        and res["latency_ms"]["combined"]["any_alert"]["p95_ms"] is not None
    ):
        out["test.combined.latency_p95_ms"] = res["latency_ms"]["combined"]["any_alert"]["p95_ms"]
    return {k: float(v) for k, v in out.items()}
