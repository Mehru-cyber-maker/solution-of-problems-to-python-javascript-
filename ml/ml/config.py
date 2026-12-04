"""ML configuration from the environment.

Thresholds live in configuration, not in code (CLAUDE.md "ML rules"): ``ML_XGB_THRESHOLD`` and
``ML_IFOREST_THRESHOLD`` override the thresholds recommended by training (stored in the model
bundle); the admin settings (``mav:settings``, ADR-0008) override both at run time. The "known"
sys_ids and endpoints that the features compare against mirror the sensor's own configuration (same
``SENSOR_*`` variables), so the sensor, training and inference agree on what the legitimate system
looks like.
"""

from __future__ import annotations

import os
import socket
from collections.abc import Mapping
from dataclasses import dataclass, field
from os import environ
from pathlib import Path

from dronenet_common.features import FeatureContext

# MLflow reports usage telemetry to an outside service unless told not to. Sentinel never sends
# data to third parties (CLAUDE.md), so these are forced (not defaulted) before mlflow is imported.
PRIVACY_ENV: dict[str, str] = {
    "MLFLOW_DISABLE_TELEMETRY": "true",
    "DO_NOT_TRACK": "true",
    "MLFLOW_DISABLE_AGENT_HINT": "1",
}


def disable_outbound_telemetry() -> None:
    """Force third-party telemetry off for this process (call before importing mlflow)."""
    os.environ.update(PRIVACY_ENV)


def _opt_float(value: str | None) -> float | None:
    return float(value) if value not in (None, "") else None


@dataclass(frozen=True)
class MlConfig:
    drones: int = 3
    drone_host: str = "127.0.0.1"
    drone_base_port: int = 14580
    gcs_host: str = "127.0.0.1"
    gcs_port: int = 14550
    gcs_sys_ids: frozenset[int] = frozenset({255})
    redis_url: str = "redis://localhost:6379/0"
    model_dir: Path = Path("models/current")
    # Optional MLflow model URI (e.g. models:/sentinel-classifier@serving); fetched into model_dir.
    model_uri: str | None = None
    # None: use the threshold recommended by training (stored in the bundle).
    xgb_threshold: float | None = None
    iforest_threshold: float | None = None
    dedup_window_s: float = 10.0  # one open alert per incident key for this long after its last hit
    update_interval_s: float = 2.0  # min time between re-publishing a growing alert
    max_evidence: int = 50
    shap_top_k: int = 5
    min_window_messages: int = 1  # silent windows are not scored
    consumer_group: str = "ml"
    consumer_name: str = field(default_factory=socket.gethostname)
    read_count: int = 500
    block_ms: int = 200
    settings_poll_s: float = 0.5  # how often mav:settings is checked for a new snapshot
    alerts_maxlen: int = 100_000
    mlflow_tracking_uri: str = "sqlite:///mlruns/mlflow.db"
    mlflow_experiment: str = "dronenet-sentinel"
    registered_model: str = "sentinel-classifier"
    metrics_host: str = "127.0.0.1"
    metrics_port: int = 9102

    @property
    def drone_sys_ids(self) -> frozenset[int]:
        return frozenset(range(1, self.drones + 1))

    @property
    def known_sys_ids(self) -> frozenset[int]:
        return self.drone_sys_ids | self.gcs_sys_ids

    @property
    def known_endpoints(self) -> frozenset[tuple[str, int]]:
        drones = {(self.drone_host, self.drone_base_port + i) for i in range(self.drones)}
        return frozenset(drones | {(self.gcs_host, self.gcs_port)})

    def feature_context(self) -> FeatureContext:
        return FeatureContext(
            known_sys_ids=self.known_sys_ids, known_endpoints=self.known_endpoints
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> MlConfig:
        e = environ if env is None else env

        def get(key: str, default: str) -> str:
            return e.get(key, default)

        return cls(
            drones=int(get("SENSOR_DRONES", "3")),
            drone_host=get("SENSOR_DRONE_HOST", "127.0.0.1"),
            drone_base_port=int(get("SENSOR_DRONE_BASE_PORT", "14580")),
            gcs_host=get("SENSOR_GCS_HOST", "127.0.0.1"),
            gcs_port=int(get("SENSOR_GCS_PORT", "14550")),
            gcs_sys_ids=frozenset(
                int(x) for x in get("SENSOR_GCS_SYS_IDS", "255").split(",") if x.strip()
            ),
            redis_url=get("REDIS_URL", "redis://localhost:6379/0"),
            model_dir=Path(get("ML_MODEL_DIR", "models/current")),
            model_uri=e.get("ML_MODEL_URI") or None,
            xgb_threshold=_opt_float(e.get("ML_XGB_THRESHOLD")),
            iforest_threshold=_opt_float(e.get("ML_IFOREST_THRESHOLD")),
            dedup_window_s=float(get("ML_DEDUP_WINDOW_S", "10")),
            update_interval_s=float(get("ML_ALERT_UPDATE_S", "2")),
            max_evidence=int(get("ML_MAX_EVIDENCE", "50")),
            settings_poll_s=float(get("ML_SETTINGS_POLL_S", "0.5")),
            consumer_name=get("ML_CONSUMER_NAME", socket.gethostname()),
            alerts_maxlen=int(get("STREAM_MAXLEN_DEFAULT", "100000")),
            mlflow_tracking_uri=get("MLFLOW_TRACKING_URI", "sqlite:///mlruns/mlflow.db"),
            mlflow_experiment=get("MLFLOW_EXPERIMENT", "dronenet-sentinel"),
            registered_model=get("ML_REGISTERED_MODEL", "sentinel-classifier"),
            metrics_host=get("ML_METRICS_HOST", "127.0.0.1"),
            metrics_port=int(get("ML_METRICS_PORT", "9102")),
        )
