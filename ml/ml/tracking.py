"""MLflow experiment tracking and model registry (FR-22).

Every training run logs its parameters, the dataset hash, the feature list and version, the split,
the metrics and the evaluation artifacts. The model bundle is logged as an MLflow *pyfunc* model
(the bundle directory travels as its artifact) and registered as ``sentinel-classifier``; the
version that should serve gets the registry alias ``serving`` (aliases replace the deprecated
stages), so the inference service can load ``models:/sentinel-classifier@serving``.

Default tracking store: a local SQLite file (``sqlite:///mlruns/mlflow.db``), no server needed;
``MLFLOW_TRACKING_URI`` points it at the compose MLflow server instead. Third-party telemetry is
forced off before mlflow is imported (see ml.config).
"""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

from ml.config import disable_outbound_telemetry

disable_outbound_telemetry()

import mlflow  # noqa: E402
import mlflow.pyfunc  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from mlflow.tracking import MlflowClient  # noqa: E402

from ml.bundle import META_FILE, ModelBundle  # noqa: E402

SERVING_ALIAS = "serving"
BUNDLE_ARTIFACT = "bundle"
PIP_REQUIREMENTS = [
    "dronenet-common",
    "dronenet-ml",
    "scikit-learn==1.7.2",
    "xgboost-cpu==3.1.1",
    "numpy==2.2.6",
    "pandas==2.3.3",
    "joblib==1.5.2",
]


class SentinelModel(mlflow.pyfunc.PythonModel):  # type: ignore[misc]
    """pyfunc wrapper: input = window feature rows, output = class probabilities + anomaly score."""

    def load_context(self, context: Any) -> None:
        self.bundle = ModelBundle.load(context.artifacts[BUNDLE_ARTIFACT])

    def predict(self, context: Any, model_input: pd.DataFrame, params: Any = None) -> pd.DataFrame:
        x = model_input[self.bundle.feature_names].to_numpy(dtype=np.float64)
        proba, anomaly = self.bundle.predict(x)
        out = pd.DataFrame(proba, columns=self.bundle.classes)
        out["anomaly_score"] = anomaly
        return out


def _flat(prefix: str, d: dict[str, Any]) -> dict[str, float]:
    out: dict[str, float] = {}
    for k, v in d.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(_flat(f"{key}.", v))
        elif isinstance(v, int | float) and not isinstance(v, bool) and np.isfinite(v):
            out[key] = float(v)
    return out


def log_training(
    bundle: ModelBundle,
    bundle_dir: str | Path,
    *,
    tracking_uri: str,
    experiment: str,
    registered_model: str | None,
    metrics: dict[str, Any] | None = None,
    artifacts: list[str | Path] = (),  # type: ignore[assignment]
    dataset_card: dict[str, Any] | None = None,
    set_serving_alias: bool = True,
) -> dict[str, Any]:
    """Log one training run; returns ``{"run_id", "model_uri", "registered_version"}``."""
    if tracking_uri.startswith("sqlite:///"):
        Path(tracking_uri.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(experiment)
    with mlflow.start_run(run_name=bundle.model_version) as run:
        mlflow.set_tags(
            {
                "model_version": bundle.model_version,
                "iforest_version": bundle.iforest_version,
                "dataset_hash": bundle.dataset_hash,
                "features_version": str(bundle.features_version),
                "synthetic_data": str(bundle.synthetic).lower(),
            }
        )
        mlflow.log_params({**bundle.params, "features": ",".join(bundle.feature_names)})
        mlflow.log_params({f"threshold.{k}": v for k, v in bundle.thresholds.items()})
        mlflow.log_metrics(_flat("calib.", bundle.calib_metrics))
        if metrics:
            mlflow.log_metrics(_flat("", metrics))
        mlflow.log_dict(bundle.split_info, "split_info.json")
        if dataset_card:
            mlflow.log_dict(dataset_card, "dataset_card.json")
        for a in artifacts:
            p = Path(a)
            if p.is_dir():
                mlflow.log_artifacts(str(p), artifact_path=p.name)
            elif p.exists():
                mlflow.log_artifact(str(p))
        # Log a copy that records the run id, so a bundle fetched from the registry knows its run.
        with tempfile.TemporaryDirectory() as tmp:
            staged = Path(tmp) / BUNDLE_ARTIFACT
            shutil.copytree(bundle_dir, staged)
            meta = json.loads((staged / META_FILE).read_text(encoding="utf-8"))
            meta["mlflow_run_id"] = run.info.run_id
            (staged / META_FILE).write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
            info = mlflow.pyfunc.log_model(
                name="model",
                python_model=SentinelModel(),
                artifacts={BUNDLE_ARTIFACT: str(staged)},
                pip_requirements=PIP_REQUIREMENTS,
                registered_model_name=registered_model,
            )
    result: dict[str, Any] = {"run_id": run.info.run_id, "model_uri": info.model_uri}
    if registered_model:
        version = info.registered_model_version
        result["registered_version"] = version
        client = MlflowClient()
        client.set_model_version_tag(
            registered_model, version, "model_version", bundle.model_version
        )
        if set_serving_alias:
            client.set_registered_model_alias(registered_model, SERVING_ALIAS, version)
    return result


def fetch_bundle(model_uri: str, dest: str | Path, *, tracking_uri: str) -> Path:
    """Download the bundle of a logged/registered model (e.g. ``models:/name@serving``)."""
    mlflow.set_tracking_uri(tracking_uri)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    local = Path(mlflow.artifacts.download_artifacts(artifact_uri=model_uri, dst_path=str(dest)))
    found = next((p.parent for p in local.rglob(META_FILE)), None)
    if found is None:
        raise FileNotFoundError(f"no {META_FILE} in {model_uri}")
    return found
