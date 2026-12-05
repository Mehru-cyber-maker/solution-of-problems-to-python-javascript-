"""FR-19: the Isolation Forest is trained on normal windows only and flags unseen attack types."""

from __future__ import annotations

import numpy as np
import pytest

from ml.bundle import NORMAL_INDEX, ModelBundle, decide
from ml.dataset import CLASSES, Dataset
from ml.split import Split
from ml.train import TrainOptions, _xy, train


def test_anomaly_scores_are_higher_for_attacks(
    mini_bundle: ModelBundle, mini_dataset: Dataset, mini_split: Split
) -> None:
    x, y = _xy(mini_dataset.frame, mini_split.test)
    s = mini_bundle.anomaly_score(x)
    assert np.median(s[y != NORMAL_INDEX]) > np.median(s[y == NORMAL_INDEX])


def test_iforest_threshold_is_chosen_on_calibration_normals(
    mini_bundle: ModelBundle,
) -> None:
    m = mini_bundle.threshold_method
    assert m["n_calibration_normal_windows"] > 0
    assert 0.5 <= mini_bundle.thresholds["iforest"] <= 1.0


@pytest.mark.parametrize("unseen", ["flooding", "command_injection"])
def test_an_attack_type_never_trained_on_is_still_flagged(
    unseen: str, mini_dataset: Dataset, mini_split: Split
) -> None:
    """Leave-one-type-out: the classifier has no class for it; the policy must still alert."""
    f = mini_dataset.frame
    seen = (f["label"].astype(str) != unseen).to_numpy()
    no_type = Split(fit=mini_split.fit & seen, calib=mini_split.calib & seen, test=mini_split.test)
    bundle = train(mini_dataset, no_type, TrainOptions(n_estimators=60))
    assert unseen not in bundle.split_info["classes_trained"]
    x, y = _xy(f, mini_split.test)
    proba, anomaly = bundle.predict(x)
    assert (proba[:, CLASSES.index(unseen)] == 0).all()
    target = y == CLASSES.index(unseen)
    alerted = [
        decide(p, a, bundle.thresholds) is not None
        for p, a in zip(proba[target], anomaly[target], strict=True)
    ]
    assert np.mean(alerted) > 0.5


def test_fast_scoring_equals_scikit_learn(mini_bundle: ModelBundle, mini_dataset: Dataset) -> None:
    x = mini_dataset.features.to_numpy(dtype=np.float64)
    np.testing.assert_allclose(
        mini_bundle.anomaly_score(x), -mini_bundle.iforest.score_samples(x), rtol=1e-12
    )
