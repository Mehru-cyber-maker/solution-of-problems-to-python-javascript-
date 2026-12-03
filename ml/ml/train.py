"""Training: Isolation Forest (normal only) + XGBoost (9 classes), calibrated (FR-19, FR-20).

Modelling decisions (defended in ml/model_card.md):

* **XGBoost** on the 21 window features: tabular, small, non-linear interactions (rate x sender
  novelty), fast (<1 ms per window), and exact SHAP values via TreeExplainer.
* **Class imbalance** (normal is ~94 % of windows): balanced sample weights ``n / (k * n_c)``, no
  resampling, so the temporal structure of the windows is untouched.
* **Calibration:** per-class sigmoid (Platt) on the held-out calibration split
  (``CalibratedClassifierCV(FrozenEstimator(xgb))``), because the sample weights distort the raw
  probabilities; sigmoid rather than isotonic because some attack classes have only ~100
  calibration windows and isotonic overfits small sets.
* **Isolation Forest** trained on normal windows only: it needs no attack labels, so it is the
  safety net for attacks the classifier has never seen (leave-one-type-out experiment).
* **Thresholds** are chosen on the calibration split, never on the test split: the lowest threshold
  whose false-positive rate on calibration *normal* windows is at most ``max_fp_rate``. They are
  stored in the bundle as recommendations; ``ML_XGB_THRESHOLD`` / ``ML_IFOREST_THRESHOLD`` (and in
  Phase 6 the admin settings) override them.
* Fixed seeds everywhere; ``n_jobs`` is fixed too because XGBoost's ``hist`` results depend on it.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import IsolationForest
from sklearn.frozen import FrozenEstimator
from sklearn.metrics import log_loss
from xgboost import XGBClassifier

from dronenet_common.features import FEATURE_NAMES, FEATURES_VERSION
from ml.bundle import NORMAL_INDEX, Classifier, ModelBundle
from ml.dataset import CLASSES, Dataset, class_weights
from ml.split import Split


@dataclass(frozen=True)
class TrainOptions:
    seed: int = 42
    n_estimators: int = 300
    max_depth: int = 6
    learning_rate: float = 0.1
    subsample: float = 0.8
    colsample_bytree: float = 0.8
    min_child_weight: float = 1.0
    n_jobs: int = 4
    iforest_estimators: int = 100  # Liu et al. (2008) defaults: 100 trees, 256 samples
    iforest_max_samples: int = 256
    calibration: str = "sigmoid"  # "sigmoid" | "none"
    # Max share of calibration normal windows above the threshold (1e-4 = 1 in 10,000 windows).
    max_fp_rate: float = 1e-4
    xgb_threshold_floor: float = 0.5
    iforest_threshold_floor: float = 0.55


def _xy(frame: pd.DataFrame, mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    sub = frame.loc[mask]
    x = sub[list(FEATURE_NAMES)].to_numpy(dtype=np.float64)
    y = np.array([CLASSES.index(str(v)) for v in sub["label"]], dtype=np.int64)
    return x, y


def fit_classifier(
    x_fit: np.ndarray,
    y_fit: np.ndarray,
    x_cal: np.ndarray | None,
    y_cal: np.ndarray | None,
    opts: TrainOptions,
) -> tuple[Classifier, dict[str, Any]]:
    present = sorted(int(c) for c in np.unique(y_fit))
    to_local = {c: i for i, c in enumerate(present)}
    y_local = np.array([to_local[c] for c in y_fit])
    weights = class_weights(y_local)
    xgb = XGBClassifier(
        n_estimators=opts.n_estimators,
        max_depth=opts.max_depth,
        learning_rate=opts.learning_rate,
        subsample=opts.subsample,
        colsample_bytree=opts.colsample_bytree,
        min_child_weight=opts.min_child_weight,
        objective="multi:softprob",
        tree_method="hist",
        random_state=opts.seed,
        n_jobs=opts.n_jobs,
        eval_metric="mlogloss",
    )
    xgb.fit(x_fit, y_local, sample_weight=np.array([weights[c] for c in y_local]))
    info: dict[str, Any] = {"classes_trained": [CLASSES[c] for c in present]}

    calibrated = None
    if opts.calibration != "none" and x_cal is not None and y_cal is not None and len(y_cal):
        keep = np.isin(y_cal, present)  # classes the model never saw cannot be calibrated
        y_cal_local = np.array([to_local[c] for c in y_cal[keep]])
        missing = sorted(set(range(len(present))) - set(y_cal_local.tolist()))
        if missing:
            info["calibration_skipped"] = (
                f"no calibration windows for {[CLASSES[present[i]] for i in missing]}"
            )
        else:
            calibrated = CalibratedClassifierCV(FrozenEstimator(xgb), method=opts.calibration)
            calibrated.fit(x_cal[keep], y_cal_local)
            labels = list(range(len(present)))
            info["calib_log_loss_raw"] = float(
                log_loss(y_cal_local, xgb.predict_proba(x_cal[keep]), labels=labels)
            )
            info["calib_log_loss_calibrated"] = float(
                log_loss(y_cal_local, calibrated.predict_proba(x_cal[keep]), labels=labels)
            )
    return Classifier(raw=xgb, calibrated=calibrated, present=present), info


def fit_iforest(x_normal: np.ndarray, opts: TrainOptions) -> IsolationForest:
    model = IsolationForest(
        n_estimators=opts.iforest_estimators,
        max_samples=min(opts.iforest_max_samples, len(x_normal)),
        contamination="auto",
        random_state=opts.seed,
        n_jobs=opts.n_jobs,
    )
    return model.fit(x_normal)


def choose_threshold(normal_scores: np.ndarray, max_fp_rate: float, floor: float) -> float:
    """Lowest threshold with <= max_fp_rate of the normal scores at or above it (never < floor)."""
    if len(normal_scores) == 0:
        return floor
    s = np.sort(normal_scores)[::-1]
    allowed = int(np.floor(max_fp_rate * len(s)))  # normal windows allowed at/above threshold
    thr = float(np.nextafter(s[allowed], np.inf)) if allowed < len(s) else float(s[-1])
    return float(min(max(thr, floor), 1.0))


def _version(prefix: str, dataset_hash: str, params: dict[str, Any], day: str) -> str:
    digest = hashlib.sha256((dataset_hash + json.dumps(params, sort_keys=True)).encode())
    return f"{prefix}-{day}-{digest.hexdigest()[:4]}"


def train(
    ds: Dataset,
    split: Split,
    opts: TrainOptions | None = None,
    *,
    now: float | None = None,
) -> ModelBundle:
    """Fit both models on ``split.fit``, calibrate and pick thresholds on ``split.calib``."""
    opts = opts or TrainOptions()
    frame = ds.frame
    x_fit, y_fit = _xy(frame, split.fit)
    x_cal, y_cal = _xy(frame, split.calib)
    if len(np.unique(y_fit)) < 2:
        raise ValueError("training split needs normal and at least one attack class")

    classifier, clf_info = fit_classifier(x_fit, y_fit, x_cal, y_cal, opts)
    iforest = fit_iforest(x_fit[y_fit == NORMAL_INDEX], opts)

    dhash = ds.card.get("dataset_hash") or ""
    params = asdict(opts)
    stamp = time.gmtime(time.time() if now is None else now)
    day = time.strftime("%Y-%m-%d", stamp)
    bundle = ModelBundle(
        classifier=classifier,
        iforest=iforest,
        feature_names=list(FEATURE_NAMES),
        features_version=FEATURES_VERSION,
        thresholds={},
        model_version=_version("xgb", dhash, params, day),
        iforest_version=_version("iforest", dhash, params, day),
        dataset_hash=dhash,
        trained_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", stamp),
        params=params,
        split_info={**split.info, **clf_info},
        feature_context=ds.card.get("feature_context", {}),
        synthetic=bool(ds.card.get("source", {}).get("synthetic", False)),
    )

    cal_normal = x_cal[y_cal == NORMAL_INDEX]
    if len(cal_normal) == 0:  # no calibration split: fall back to the training normals
        cal_normal = x_fit[y_fit == NORMAL_INDEX]
    proba, anomaly = bundle.predict(cal_normal)
    attack_p = 1.0 - proba[:, NORMAL_INDEX]
    bundle.thresholds = {
        "xgb": choose_threshold(attack_p, opts.max_fp_rate, opts.xgb_threshold_floor),
        "iforest": choose_threshold(anomaly, opts.max_fp_rate, opts.iforest_threshold_floor),
    }
    bundle.threshold_method = {
        "rule": "lowest threshold with <= max_fp_rate of calibration normal windows above it",
        "max_fp_rate": opts.max_fp_rate,
        "n_calibration_normal_windows": len(cal_normal),
        "floors": {
            "xgb": opts.xgb_threshold_floor,
            "iforest": opts.iforest_threshold_floor,
        },
    }
    bundle.calib_metrics = {
        k: v for k, v in clf_info.items() if k.startswith("calib_") and isinstance(v, float)
    }
    return bundle


def label_counts(frame: pd.DataFrame, mask: np.ndarray) -> dict[str, int]:
    counts = frame.loc[mask, "label"].astype(str).value_counts()
    return {c: int(counts.get(c, 0)) for c in CLASSES}
