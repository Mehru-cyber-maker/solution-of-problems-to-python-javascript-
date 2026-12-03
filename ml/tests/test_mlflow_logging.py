"""FR-22: every training run is tracked in MLflow and the serving model is registered."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from ml.bundle import ModelBundle
from ml.dataset import Dataset

mlflow = pytest.importorskip("mlflow")


def test_run_logs_params_metrics_and_registers_the_serving_model(
    mini_bundle: ModelBundle, mini_dataset: Dataset, tmp_path: Path
) -> None:
    from mlflow.tracking import MlflowClient

    from ml.tracking import SERVING_ALIAS, fetch_bundle, log_training

    uri = f"sqlite:///{tmp_path}/mlruns/mlflow.db"
    bdir = mini_bundle.save(tmp_path / "bundle")
    res = log_training(
        mini_bundle,
        bdir,
        tracking_uri=uri,
        experiment="test",
        registered_model="sentinel-classifier",
        metrics={"test": {"macro_f1": 0.9}},
        dataset_card=mini_dataset.card,
    )
    client = MlflowClient(tracking_uri=uri)
    run = client.get_run(res["run_id"])
    assert run.data.tags["dataset_hash"] == mini_dataset.card["dataset_hash"]
    assert run.data.tags["model_version"] == mini_bundle.model_version
    assert run.data.params["seed"] == "42"
    assert run.data.params["features"].split(",") == mini_bundle.feature_names
    assert run.data.metrics["test.macro_f1"] == 0.9
    mv = client.get_model_version_by_alias("sentinel-classifier", SERVING_ALIAS)
    assert str(mv.version) == str(res["registered_version"])
    assert mv.tags["model_version"] == mini_bundle.model_version

    fetched = fetch_bundle(
        f"models:/sentinel-classifier@{SERVING_ALIAS}", tmp_path / "f", tracking_uri=uri
    )
    loaded = ModelBundle.load(fetched)
    assert loaded.mlflow_run_id == res["run_id"]
    x = mini_dataset.features.to_numpy()[:10]
    np.testing.assert_array_equal(loaded.predict(x)[0], mini_bundle.predict(x)[0])
