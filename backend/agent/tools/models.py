"""The deployed ``ml`` bundle for ``run_anomaly_model``, loaded lazily and once.

The backend imports the ``ml`` package as a library (same feature code, same bundle, same SHAP as
the inference service), so the agent's re-score of a window matches what raised the alert.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class LoadedModel:
    bundle: Any  # ml.bundle.ModelBundle
    explainer: Any  # ml.explain.Explainer


class ModelProvider(Protocol):
    def get(self) -> LoadedModel: ...


class ModelUnavailableError(RuntimeError):
    pass


class BundleModelProvider:
    """Loads ``<model_dir>/{model.joblib,metadata.json}`` on first use (integrity-checked)."""

    def __init__(self, model_dir: str | Path) -> None:
        self.model_dir = Path(model_dir)
        self._lock = threading.Lock()
        self._loaded: LoadedModel | None = None

    def get(self) -> LoadedModel:
        with self._lock:
            if self._loaded is None:
                try:
                    from ml.bundle import ModelBundle
                    from ml.explain import Explainer
                except ImportError as exc:  # the ml package is not installed in this image
                    raise ModelUnavailableError("the ml package is not installed") from exc
                if not (self.model_dir / "metadata.json").is_file():
                    raise ModelUnavailableError(f"no model bundle in {self.model_dir}")
                bundle = ModelBundle.load(self.model_dir).for_serving()
                self._loaded = LoadedModel(bundle, Explainer(bundle))
            return self._loaded
