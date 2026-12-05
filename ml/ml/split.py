"""Run-level, time-aware train/calibration/test splits (FR-17). Never random row splits.

Adjacent windows overlap by 90 % (1 s window, 100 ms hop), so a random row split would put
near-copies of the same traffic in train and test and inflate every score. Instead, whole *groups*
(one attack run, or one stretch of normal flight) go to exactly one part:

* attack runs: the held-out **seed(s)** form the test set (default: the highest 30 % of seeds,
  at least one - e.g. seed 3 of 1-3, seeds 4-5 of 1-5), so test runs
  have different random timing, targets and attacker ports than anything trained on; without seed
  metadata, the latest 25 % of runs (by time) are held out instead;
* normal groups: the **latest** 25 % (by time) are the test set;
* calibration (for probability calibration and threshold choice) is held out from training the
  same way: one run per attack type and the latest 20 % of the remaining normal groups.

**Training-only groups** (ADR-0018: hard-case sessions, ``train_only`` true) never enter the test
set and never change which original groups are tested: the selection above runs on the original
groups only. Of the training-only groups (by start time), every 5th goes to calibration - which
is where thresholds are tuned - and the rest to fitting.

**Purge:** a window whose 1 s span starts before its group starts also contains the previous
group's traffic; those windows are dropped from every part, so no packet is seen on both sides.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from dronenet_common.features import WINDOW_S


@dataclass
class Split:
    fit: np.ndarray  # boolean masks over the dataset rows
    calib: np.ndarray
    test: np.ndarray
    info: dict[str, Any] = field(default_factory=dict)

    def groups(self, frame: pd.DataFrame, part: str) -> set[str]:
        mask = getattr(self, part)
        return set(frame.loc[mask, "group"].unique())


def purge_mask(frame: pd.DataFrame, window_s: float = WINDOW_S) -> np.ndarray:
    """True for windows that lie entirely inside their own group."""
    return (frame["window_end"] - window_s >= frame["group_start"] - 1e-9).to_numpy()


def _group_table(frame: pd.DataFrame) -> pd.DataFrame:
    return (
        frame.groupby("group", sort=False)
        .agg(
            kind=("group_kind", "first"),
            seed=("seed", "first"),
            param_set=("param_set", "first"),
            run_attack_type=("run_attack_type", "first"),
            start=("group_start", "min"),
            train_only=("train_only", "max"),
        )
        .sort_values("start")
    )


def run_level_split(
    frame: pd.DataFrame,
    *,
    test_seeds: set[int] | None = None,
    normal_test_frac: float = 0.25,
    normal_calib_frac: float = 0.2,
    attack_test_frac: float = 0.25,
    seed_test_frac: float = 0.3,
    purge: bool = True,
) -> Split:
    if "train_only" not in frame.columns:  # datasets built before ADR-0018
        frame = frame.assign(train_only=False)
    g_all = _group_table(frame)
    hard = g_all[g_all["train_only"].astype(bool)]
    g = g_all[~g_all["train_only"].astype(bool)]
    attack = g[g["kind"] == "attack_run"]
    normal = g[g["kind"] == "normal"]

    seeds = sorted(int(s) for s in attack["seed"].dropna().unique())
    if seeds:
        n_seeds = max(1, math.ceil(len(seeds) * seed_test_frac))  # >= 30 % of runs held out
        test_seeds = test_seeds or set(seeds[-n_seeds:])
        is_test = attack["seed"].isin(sorted(test_seeds)).fillna(False)
        test_attack = set(attack.index[is_test.to_numpy(dtype=bool)])
        how = f"held-out seeds {sorted(test_seeds)}"
    else:
        n_test = max(1, round(len(attack) * attack_test_frac)) if len(attack) else 0
        test_attack = set(attack.index[len(attack) - n_test :])
        how = f"latest {attack_test_frac:.0%} of runs by time"
    train_attack = attack.drop(index=list(test_attack))
    calib_attack: set[str] = set()
    for _atype, runs in train_attack.groupby("run_attack_type"):
        if len(runs) >= 2:  # keep at least one run of every type for fitting
            calib_attack.add(runs.index[-1])  # the latest run of that type

    n_norm_test = round(len(normal) * normal_test_frac)
    test_normal = set(normal.index[len(normal) - n_norm_test :]) if n_norm_test else set()
    rest = normal.drop(index=list(test_normal))
    n_norm_calib = round(len(rest) * normal_calib_frac)
    calib_normal = set(rest.index[len(rest) - n_norm_calib :]) if n_norm_calib else set()

    calib_hard = {name for i, name in enumerate(hard.index) if i % 5 == 4}

    test_groups = test_attack | test_normal
    calib_groups = calib_attack | calib_normal | calib_hard
    group = frame["group"]
    keep = purge_mask(frame) if purge else np.ones(len(frame), dtype=bool)
    test = group.isin(test_groups).to_numpy() & keep
    calib = group.isin(calib_groups).to_numpy() & keep
    fit = ~group.isin(test_groups | calib_groups).to_numpy() & keep
    info = {
        "method": "run-level",
        "attack_test": how,
        "n_groups": {
            "fit": int(len(g_all) - len(test_groups) - len(calib_groups)),
            "calib": len(calib_groups),
            "test": len(test_groups),
        },
        "n_attack_runs": {
            "calib": len(calib_attack),
            "test": len(test_attack),
            "fit": len(attack) - len(test_attack) - len(calib_attack),
        },
        "n_normal_groups": {
            "calib": len(calib_normal),
            "test": len(test_normal),
            "fit": len(normal) - len(test_normal) - len(calib_normal),
        },
        "n_train_only_groups": {"calib": len(calib_hard), "fit": len(hard) - len(calib_hard)},
        "n_windows": {
            "fit": int(fit.sum()),
            "calib": int(calib.sum()),
            "test": int(test.sum()),
        },
        "purged_windows": int((~keep).sum()),
    }
    return Split(fit=fit, calib=calib, test=test, info=info)


def generalisation_split(
    frame: pd.DataFrame, *, holdout_param_set: int, test_seeds: set[int] | None = None
) -> Split:
    """Train without one attack parameter set; test on it (held-out seed runs only).

    Measures generalisation to attack *variants* the classifier never saw (different rates,
    message types or targets of the same attack type).
    """
    base = run_level_split(frame, test_seeds=test_seeds)
    pset = frame["param_set"]
    is_holdout = (pset == holdout_param_set).fillna(False).to_numpy(dtype=bool)
    is_normal_group = (frame["group_kind"] == "normal").to_numpy()
    # Hard-case attack variants (ADR-0018) carry no parameter set and could resemble the held-out
    # one, so they stay out here: this split measures variants the classifier never saw.
    train_only = frame["train_only"] if "train_only" in frame.columns else False
    is_hard_attack = (
        pd.Series(train_only, index=frame.index).astype(bool) & ~(frame["group_kind"] == "normal")
    ).to_numpy()
    fit = base.fit & ~is_holdout & ~is_hard_attack
    calib = base.calib & ~is_holdout & ~is_hard_attack
    test = base.test & (is_holdout | is_normal_group)
    info = dict(base.info)
    info.update(
        {
            "method": "generalisation",
            "holdout_param_set": holdout_param_set,
            "n_windows": {
                "fit": int(fit.sum()),
                "calib": int(calib.sum()),
                "test": int(test.sum()),
            },
        }
    )
    return Split(fit=fit, calib=calib, test=test, info=info)


def assert_no_leakage(frame: pd.DataFrame, split: Split) -> None:
    """Raise if any group (run or normal stretch) appears in two parts."""
    parts = {p: split.groups(frame, p) for p in ("fit", "calib", "test")}
    for a, b in (("fit", "calib"), ("fit", "test"), ("calib", "test")):
        shared = parts[a] & parts[b]
        if shared:
            raise AssertionError(f"groups in both {a} and {b}: {sorted(shared)[:5]}")
