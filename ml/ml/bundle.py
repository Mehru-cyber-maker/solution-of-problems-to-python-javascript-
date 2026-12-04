"""The model bundle: everything inference needs, saved as one directory.

``model.joblib`` holds the calibrated XGBoost classifier, the raw booster (for SHAP) and the
Isolation Forest; ``metadata.json`` holds versions, the dataset hash, the feature list, the
recommended thresholds and the sha256 of ``model.joblib``. joblib files are pickles, which can run
code when loaded, so :meth:`ModelBundle.load` refuses a file whose hash does not match its metadata;
only load bundles you trained (see ml/model_card.md).

:func:`decide` is the single decision policy, shared by the evaluation and the inference service:
alert if the classifier's attack probability ``1 - P(normal)`` reaches its threshold (attack type =
most likely attack class), else if the Isolation Forest's anomaly score reaches its threshold
(attack type = the classifier's most likely attack class, score = anomaly score). The classifier's
threshold can be set per attack type (admin settings, ADR-0008): the threshold of the *predicted*
attack type applies, and a type without its own threshold uses the global one.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import joblib
import numpy as np

from dronenet_common import AttackType
from ml.dataset import CLASSES

MODEL_FILE = "model.joblib"
META_FILE = "metadata.json"
NORMAL_INDEX = CLASSES.index(AttackType.NORMAL.value)


class BundleIntegrityError(RuntimeError):
    """model.joblib does not match the hash recorded in metadata.json."""


class Classifier:
    """XGBoost + per-class sigmoid calibration, mapped onto the full 9-class space.

    A classifier trained without some classes (the leave-one-type-out experiment) still returns
    probabilities for all of CLASSES; the missing classes get 0.
    """

    def __init__(self, raw: Any, calibrated: Any | None, present: list[int]) -> None:
        self.raw = raw  # XGBClassifier on local labels 0..k-1
        self.calibrated = calibrated  # CalibratedClassifierCV or None
        self.present = present  # CLASSES index of each local label

    def predict_proba(self, x: np.ndarray, *, calibrated: bool = True) -> np.ndarray:
        model = self.calibrated if (calibrated and self.calibrated is not None) else self.raw
        local = model.predict_proba(x)
        out = np.zeros((x.shape[0], len(CLASSES)))
        out[:, self.present] = local
        return out

    def local_index(self, class_index: int) -> int | None:
        return self.present.index(class_index) if class_index in self.present else None


@dataclass
class Decision:
    attack_type: AttackType
    score: float
    source: str  # "xgb" | "iforest"
    class_index: int


def attack_class(proba_row: np.ndarray) -> int:
    attack = np.array(proba_row, dtype=float)
    attack[NORMAL_INDEX] = -1.0
    return int(np.argmax(attack))


def decide(
    proba_row: np.ndarray,
    iforest_score: float,
    thresholds: Mapping[str, float],
    per_type: Mapping[str, float] | None = None,
) -> Decision | None:
    """``thresholds``: {"xgb", "iforest"}; ``per_type``: attack type -> classifier threshold."""
    attack_p = 1.0 - float(proba_row[NORMAL_INDEX])
    cls = attack_class(proba_row)
    xgb = (per_type or {}).get(CLASSES[cls], thresholds["xgb"])
    if attack_p >= xgb:
        return Decision(AttackType(CLASSES[cls]), float(proba_row[cls]), "xgb", cls)
    if iforest_score >= thresholds["iforest"]:
        return Decision(AttackType(CLASSES[cls]), float(iforest_score), "iforest", cls)
    return None


class FastForest:
    """Isolation Forest scoring without per-call validation and joblib dispatch.

    Same arithmetic as ``IsolationForest.score_samples`` (scikit-learn 1.7: sum over trees of
    decision-path length + average path length of the leaf - 1, then 2 ** (-depth / (T * c(psi))))
    but calls each tree's compiled ``apply`` directly: ~0.4 ms instead of ~4 ms for one hop's
    windows. Equality with scikit-learn is tested (tests/test_anomaly.py).
    """

    def __init__(self, iforest: Any) -> None:
        from sklearn.ensemble._iforest import _average_path_length

        if iforest._max_features != iforest.n_features_in_:
            raise ValueError("FastForest supports max_features=1.0 only")
        self.trees = [e.tree_ for e in iforest.estimators_]
        self.paths = [
            d + a - 1.0
            for d, a in zip(
                iforest._decision_path_lengths,
                iforest._average_path_length_per_tree,
                strict=True,
            )
        ]
        self.denominator = len(self.trees) * float(_average_path_length([iforest._max_samples])[0])

    def score(self, x: np.ndarray) -> np.ndarray:
        """Anomaly score s in (0, 1] (= -score_samples)."""
        x32 = np.ascontiguousarray(x, dtype=np.float32)
        depths = np.zeros(x32.shape[0])
        for tree, path in zip(self.trees, self.paths, strict=True):
            depths += path[tree.apply(x32)]
        if self.denominator == 0:
            return np.ones_like(depths)
        return np.power(2.0, -depths / self.denominator)


@dataclass
class ModelBundle:
    classifier: Classifier
    iforest: Any  # sklearn IsolationForest
    feature_names: list[str]
    features_version: int
    thresholds: dict[str, float]
    model_version: str
    iforest_version: str
    dataset_hash: str
    trained_at: str
    params: dict[str, Any] = field(default_factory=dict)
    split_info: dict[str, Any] = field(default_factory=dict)
    feature_context: dict[str, Any] = field(default_factory=dict)
    threshold_method: dict[str, Any] = field(default_factory=dict)
    calib_metrics: dict[str, float] = field(default_factory=dict)
    synthetic: bool = False
    mlflow_run_id: str | None = None
    classes: list[str] = field(default_factory=lambda: list(CLASSES))

    def anomaly_score(self, x: np.ndarray) -> np.ndarray:
        """Isolation Forest anomaly score s in (0, 1]: ~0.5 ordinary, -> 1 anomalous."""
        if self._fast is None:
            self._fast = FastForest(self.iforest)
        return self._fast.score(x)

    def __post_init__(self) -> None:
        self._fast: FastForest | None = None

    def predict(self, x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        return self.classifier.predict_proba(x), self.anomaly_score(x)

    def for_serving(self) -> ModelBundle:
        """Single-threaded scoring: for 1-3 rows per call, thread-pool start-up costs more than the
        work (measured: 45 ms -> 2 ms per XGBoost call), and the service runs beside other work.
        """
        self.iforest.set_params(n_jobs=1)
        self.classifier.raw.set_params(n_jobs=1)
        return self

    def metadata(self) -> dict[str, Any]:
        skip = {"classifier", "iforest"}  # the models go to model.joblib, not into JSON
        return {
            f.name: copy.deepcopy(getattr(self, f.name)) for f in fields(self) if f.name not in skip
        }

    def save(self, directory: str | Path) -> Path:
        d = Path(directory)
        d.mkdir(parents=True, exist_ok=True)
        model_path = d / MODEL_FILE
        joblib.dump({"classifier": self.classifier, "iforest": self.iforest}, model_path)
        meta = self.metadata()
        meta["sha256"] = hashlib.sha256(model_path.read_bytes()).hexdigest()
        (d / META_FILE).write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        return d

    @classmethod
    def load(cls, directory: str | Path) -> ModelBundle:
        d = Path(directory)
        meta = json.loads((d / META_FILE).read_text(encoding="utf-8"))
        model_path = d / MODEL_FILE
        digest = hashlib.sha256(model_path.read_bytes()).hexdigest()
        if digest != meta.pop("sha256", None):
            raise BundleIntegrityError(f"{model_path} does not match {d / META_FILE}; refusing")
        models = joblib.load(model_path)
        return cls(classifier=models["classifier"], iforest=models["iforest"], **meta)
