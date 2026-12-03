"""FR-20: SHAP values explain each alert (per-alert top features) and the model (global)."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from dronenet_common.features import FEATURE_NAMES
from ml.bundle import ModelBundle
from ml.dataset import CLASSES, Dataset
from ml.explain import Explainer, plot_global
from ml.split import Split
from ml.train import _xy


def test_shap_values_add_up_to_the_margin(mini_bundle: ModelBundle, mini_dataset: Dataset) -> None:
    """Local accuracy: bias + sum(SHAP) == the model's raw margin for every class."""
    x = mini_dataset.features.to_numpy()[:20]
    e = Explainer(mini_bundle)
    v = e.values(x)
    assert v.shape == (20, len(FEATURE_NAMES), len(mini_bundle.classifier.present))
    margin = mini_bundle.classifier.raw.predict(x, output_margin=True)
    import xgboost as xgb

    full = mini_bundle.classifier.raw.get_booster().predict(xgb.DMatrix(x), pred_contribs=True)
    np.testing.assert_allclose(v.sum(axis=1) + full[:, :, -1], margin, rtol=1e-4, atol=1e-4)


def test_per_alert_top_features_name_the_signal(
    mini_bundle: ModelBundle, mini_dataset: Dataset, mini_split: Split
) -> None:
    x, y = _xy(mini_dataset.frame, mini_split.test)
    e = Explainer(mini_bundle)
    gps = CLASSES.index("gps_tampering")
    top = e.top_features(x[y == gps][5], gps, k=3)
    assert 1 <= len(top) <= 3
    assert all(isinstance(n, str) and isinstance(v, float) for n, v in top)
    assert abs(top[0][1]) >= abs(top[-1][1])
    assert {n for n, _ in top} & {"gps_max_speed", "gps_max_accel"}


def test_global_importance_and_plot(
    mini_bundle: ModelBundle, mini_dataset: Dataset, tmp_path: Path
) -> None:
    e = Explainer(mini_bundle)
    gi = e.global_importance(mini_dataset.features.to_numpy()[:300])
    assert set(gi) == set(CLASSES)
    assert all(len(v) == len(FEATURE_NAMES) for v in gi.values())
    out = plot_global(gi, tmp_path / "shap.png")
    assert out.stat().st_size > 1000
