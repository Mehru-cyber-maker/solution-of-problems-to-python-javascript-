"""FR-19: XGBoost - 9 classes, balanced weights, calibrated, thresholds from calibration."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from dronenet_common.features import FEATURE_NAMES
from ml.bundle import (
    NORMAL_INDEX,
    BundleIntegrityError,
    ModelBundle,
    attack_class,
    decide,
)
from ml.dataset import CLASSES, Dataset
from ml.split import Split
from ml.train import TrainOptions, _xy, choose_threshold, train


def test_probabilities_cover_all_nine_classes(
    mini_bundle: ModelBundle, mini_dataset: Dataset, mini_split: Split
) -> None:
    x, _ = _xy(mini_dataset.frame, mini_split.test)
    proba, anomaly = mini_bundle.predict(x)
    assert proba.shape == (len(x), len(CLASSES)) == (len(x), 9)
    np.testing.assert_allclose(proba.sum(axis=1), 1.0, atol=1e-6)
    assert ((anomaly > 0) & (anomaly <= 1)).all()


def test_calibration_improves_log_loss_on_the_calibration_split(
    mini_bundle: ModelBundle,
) -> None:
    m = mini_bundle.calib_metrics
    assert m["calib_log_loss_calibrated"] < m["calib_log_loss_raw"]


def test_held_out_runs_are_mostly_classified_correctly(
    mini_bundle: ModelBundle, mini_dataset: Dataset, mini_split: Split
) -> None:
    x, y = _xy(mini_dataset.frame, mini_split.test)
    proba, anomaly = mini_bundle.predict(x)
    pred = np.array(
        [
            (d.class_index if (d := decide(p, a, mini_bundle.thresholds)) else NORMAL_INDEX)
            for p, a in zip(proba, anomaly, strict=True)
        ]
    )
    normal = y == NORMAL_INDEX
    assert (pred[normal] == NORMAL_INDEX).mean() > 0.95  # few false alarms
    # mini data: 6 normal sessions only, so the calibrated threshold is strict; full-data recall
    # is in docs/evaluation.md. Every attack *run* is alerted (test_inference_engine).
    assert (pred[~normal] != NORMAL_INDEX).mean() > 0.5


def test_version_metadata(mini_bundle: ModelBundle, mini_dataset: Dataset) -> None:
    assert mini_bundle.model_version.startswith("xgb-2025-12-03-")
    assert mini_bundle.iforest_version.startswith("iforest-2025-12-03-")
    assert mini_bundle.dataset_hash == mini_dataset.card["dataset_hash"]
    assert mini_bundle.feature_names == list(FEATURE_NAMES)
    assert set(mini_bundle.thresholds) == {"xgb", "iforest"}
    assert mini_bundle.synthetic is True


def test_training_is_deterministic(mini_dataset: Dataset, mini_split: Split) -> None:
    opts = TrainOptions(n_estimators=40, iforest_estimators=50)
    a = train(mini_dataset, mini_split, opts, now=0.0)
    b = train(mini_dataset, mini_split, opts, now=0.0)
    x, _ = _xy(mini_dataset.frame, mini_split.test)
    np.testing.assert_array_equal(a.predict(x)[0], b.predict(x)[0])
    np.testing.assert_array_equal(a.predict(x)[1], b.predict(x)[1])
    assert a.model_version == b.model_version


def test_choose_threshold() -> None:
    scores = np.linspace(0.0, 0.9, 10_000)
    thr = choose_threshold(scores, max_fp_rate=1e-3, floor=0.5)
    assert (scores >= thr).sum() <= 10
    assert choose_threshold(np.full(100, 0.1), 1e-4, floor=0.5) == 0.5  # floor
    assert choose_threshold(np.array([]), 1e-4, floor=0.6) == 0.6


def test_decide_policy() -> None:
    p = np.zeros(9)
    p[NORMAL_INDEX] = 0.2
    p[CLASSES.index("replay")] = 0.7
    p[CLASSES.index("flooding")] = 0.1
    th = {"xgb": 0.5, "iforest": 0.8}
    d = decide(p, 0.1, th)
    assert d is not None
    assert (d.attack_type.value, d.source, round(d.score, 2)) == ("replay", "xgb", 0.7)
    q = np.zeros(9)
    q[NORMAL_INDEX] = 0.9
    q[CLASSES.index("gps_tampering")] = 0.1
    assert decide(q, 0.5, th) is None
    d2 = decide(q, 0.85, th)
    assert d2 is not None
    assert (d2.attack_type.value, d2.source, d2.score) == (
        "gps_tampering",
        "iforest",
        0.85,
    )
    assert attack_class(q) != NORMAL_INDEX


def test_bundle_roundtrip_and_tamper_check(
    mini_bundle: ModelBundle, mini_dataset: Dataset, tmp_path: Path
) -> None:
    mini_bundle.save(tmp_path)
    loaded = ModelBundle.load(tmp_path)
    x = mini_dataset.features.to_numpy()[:50]
    np.testing.assert_array_equal(loaded.predict(x)[0], mini_bundle.predict(x)[0])
    assert loaded.metadata() == mini_bundle.metadata()
    with (tmp_path / "model.joblib").open("ab") as f:
        f.write(b"tampered")
    with pytest.raises(BundleIntegrityError):
        ModelBundle.load(tmp_path)
