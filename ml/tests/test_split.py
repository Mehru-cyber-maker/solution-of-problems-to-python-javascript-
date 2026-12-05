"""FR-17: splits are by run and time - no run (or normal stretch) appears in two parts."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from ml.dataset import Dataset
from ml.split import (
    Split,
    assert_no_leakage,
    generalisation_split,
    purge_mask,
    run_level_split,
)


def test_no_group_appears_in_two_parts(mini_dataset: Dataset) -> None:
    f = mini_dataset.frame
    split = run_level_split(f)
    assert_no_leakage(f, split)
    assert not (split.fit & split.test).any()
    assert not (split.calib & split.test).any()
    assert not (split.fit & split.calib).any()


def test_test_set_is_the_held_out_seed(mini_dataset: Dataset) -> None:
    f = mini_dataset.frame
    split = run_level_split(f)
    attack = f.group_kind == "attack_run"
    assert set(f.loc[split.test & attack, "seed"].unique()) == {3}
    assert set(f.loc[split.fit & attack, "seed"].unique()) <= {1, 2}
    # one calibration run per attack type, never a test run
    calib_runs = f.loc[split.calib & attack].groupby("run_id").run_attack_type.first()
    assert sorted(calib_runs) == sorted(set(calib_runs))
    assert len(calib_runs) == 8
    explicit = run_level_split(f, test_seeds={1})
    assert set(f.loc[explicit.test & attack, "seed"].unique()) == {1}


def test_normal_test_groups_are_the_latest_in_time(mini_dataset: Dataset) -> None:
    f = mini_dataset.frame
    split = run_level_split(f)
    normal = f.group_kind == "normal"
    test_start = f.loc[split.test & normal, "group_start"].min()
    train_end = f.loc[(split.fit | split.calib) & normal, "group_start"].max()
    assert test_start > train_end


def test_purge_drops_windows_that_reach_into_the_previous_group(
    mini_dataset: Dataset,
) -> None:
    f = mini_dataset.frame
    keep = purge_mask(f)
    dropped = f[~keep]
    assert len(dropped) > 0
    assert ((dropped.window_end - 1.0) < dropped.group_start).all()
    split = run_level_split(f)
    assert not (split.fit | split.calib | split.test)[~keep].any()
    assert split.info["purged_windows"] == int((~keep).sum())


def test_random_row_split_is_detected_as_leakage(mini_dataset: Dataset) -> None:
    f = mini_dataset.frame
    rng = np.random.default_rng(0)
    test = rng.random(len(f)) < 0.25
    with pytest.raises(AssertionError, match="groups in both"):
        assert_no_leakage(f, Split(fit=~test, calib=np.zeros(len(f), bool), test=test))


def _toy_frame() -> pd.DataFrame:
    rows = []
    t = 0.0
    for seed in (1, 2, 3):
        for pset in (0, 1, 2):
            for atype in ("flooding", "replay"):
                g = f"run-{atype}-{pset}-{seed}"
                for k in range(20):
                    rows.append(
                        {
                            "group": g,
                            "group_kind": "attack_run",
                            "group_start": t,
                            "run_id": g,
                            "run_attack_type": atype,
                            "seed": seed,
                            "param_set": pset,
                            "window_end": t + 1.0 + k * 0.1,
                            "label": atype if k > 5 else "normal",
                        }
                    )
                t += 100
    for n in range(8):
        for k in range(20):
            rows.append(
                {
                    "group": f"normal-{n}",
                    "group_kind": "normal",
                    "group_start": t,
                    "run_id": None,
                    "run_attack_type": "normal",
                    "seed": None,
                    "param_set": None,
                    "window_end": t + 1.0 + k * 0.1,
                    "label": "normal",
                }
            )
        t += 100
    frame = pd.DataFrame(rows)
    frame["seed"] = frame["seed"].astype("Int64")
    frame["param_set"] = frame["param_set"].astype("Int64")
    return frame


def test_generalisation_split_never_trains_on_the_held_out_parameter_set() -> None:
    f = _toy_frame()
    split = generalisation_split(f, holdout_param_set=2)
    assert_no_leakage(f, split)
    attack = f.group_kind == "attack_run"
    assert 2 not in set(f.loc[(split.fit | split.calib) & attack, "param_set"])
    assert set(f.loc[split.test & attack, "param_set"]) == {2}
    assert set(f.loc[split.test & attack, "seed"]) == {3}
    assert (f.loc[split.test, "group_kind"] == "normal").any()


def test_without_seed_metadata_the_latest_runs_are_held_out() -> None:
    f = _toy_frame()
    f["seed"] = pd.array([None] * len(f), dtype="Int64")
    split = run_level_split(f)
    assert_no_leakage(f, split)
    attack = f.group_kind == "attack_run"
    latest = f.loc[split.test & attack, "group_start"].min()
    assert latest > f.loc[split.fit & attack, "group_start"].max()


def _with_hard_cases(frame: pd.DataFrame, n: int = 12) -> pd.DataFrame:
    """Append training-only hard-case groups (ADR-0018) after every original group."""
    f = frame.assign(train_only=False)
    t = float(f["window_end"].max()) + 100
    rows = []
    for i in range(n):
        attack = i % 2 == 0
        g = f"run-hc-{i}" if attack else f"normal-hc-{i}"
        for k in range(20):
            rows.append(
                {
                    "group": g,
                    "group_kind": "attack_run" if attack else "normal",
                    "group_start": t,
                    "run_id": g if attack else None,
                    "run_attack_type": "spoofed_sysid" if attack else "normal",
                    "seed": None,  # hard-case scenario ids carry no seed or parameter set
                    "param_set": None,
                    "window_end": t + 1.0 + k * 0.1,
                    "label": "spoofed_sysid" if attack and k > 5 else "normal",
                    "train_only": True,
                }
            )
        t += 100
    extra = pd.DataFrame(rows)
    for col in ("seed", "param_set"):
        extra[col] = extra[col].astype("Int64")
    return pd.concat([f, extra], ignore_index=True)


def test_hard_cases_never_change_or_join_the_test_set() -> None:
    base = _toy_frame()
    with_hard = _with_hard_cases(base)
    before = run_level_split(base)
    after = run_level_split(with_hard)
    assert_no_leakage(with_hard, after)
    assert after.groups(with_hard, "test") == before.groups(base, "test")
    assert before.groups(base, "calib") <= after.groups(with_hard, "calib")
    hard = set(with_hard.loc[with_hard["train_only"], "group"])
    assert not hard & after.groups(with_hard, "test")
    # every 5th hard-case group (by start time) is held out for calibration / threshold tuning
    in_calib = hard & after.groups(with_hard, "calib")
    assert in_calib == {"run-hc-4", "normal-hc-9"}
    assert after.info["n_train_only_groups"] == {"calib": 2, "fit": 10}


def test_generalisation_split_keeps_hard_case_attack_variants_out() -> None:
    f = _with_hard_cases(_toy_frame())
    split = generalisation_split(f, holdout_param_set=2)
    assert_no_leakage(f, split)
    hard_attack = f["train_only"] & (f["group_kind"] == "attack_run")
    hard_normal = f["train_only"] & (f["group_kind"] == "normal")
    assert not (split.fit | split.calib | split.test)[hard_attack.to_numpy()].any()
    assert split.fit[hard_normal.to_numpy()].any()
