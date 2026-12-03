"""SHAP explanations (FR-20): per-alert top features and a global summary.

SHAP values come from XGBoost's built-in TreeSHAP (``pred_contribs=True``): the exact
Tree SHAP algorithm of Lundberg et al., the same one ``shap.TreeExplainer`` implements, run inside
XGBoost (the ``shap`` package cannot read XGBoost >= 3.1 multi-class models, and the built-in one
is faster). They are computed on the raw XGBoost model, in its margin (log-odds) space: the
sigmoid calibration on top is a monotone map per class, so it does not change which features
pushed the decision, only the probability scale.
Values are for the class the alert names, so ``shap_top_features`` answers "why this attack type".
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import xgboost as xgb

from ml.bundle import ModelBundle
from ml.dataset import CLASSES


class Explainer:
    def __init__(self, bundle: ModelBundle) -> None:
        self.bundle = bundle
        self.names = bundle.feature_names
        self._booster = bundle.classifier.raw.get_booster()

    def values(self, x: np.ndarray) -> np.ndarray:
        """SHAP values, shape (n_rows, n_features, n_local_classes); the bias term is dropped."""
        dm = xgb.DMatrix(np.atleast_2d(np.asarray(x, dtype=np.float64)), nthread=1)
        v = np.asarray(self._booster.predict(dm, pred_contribs=True))
        if v.ndim == 2:  # single-output model: (n, f + 1)
            v = v[:, None, :]
        return np.transpose(v[:, :, :-1], (0, 2, 1))

    def top_features(self, x_row: np.ndarray, class_index: int, k: int = 5) -> list[list[Any]]:
        """``[[feature, shap_value], ...]`` for one window, by |value|, largest first."""
        local = self.bundle.classifier.local_index(class_index)
        if local is None:  # class unknown to this model (leave-one-type-out); explain "not normal"
            local = self.bundle.classifier.local_index(CLASSES.index("normal"))
            sign = -1.0
        else:
            sign = 1.0
        if local is None:
            return []
        v = sign * self.values(x_row)[0, :, local]
        order = np.argsort(-np.abs(v))[:k]
        return [[self.names[i], round(float(v[i]), 4)] for i in order if v[i] != 0.0]

    def global_importance(self, x: np.ndarray) -> dict[str, dict[str, float]]:
        """Mean |SHAP| per feature for each class the model knows."""
        v = self.values(x)
        out: dict[str, dict[str, float]] = {}
        for local, cls in enumerate(self.bundle.classifier.present):
            mean = np.abs(v[:, :, local]).mean(axis=0)
            out[CLASSES[cls]] = {
                n: round(float(m), 5) for n, m in zip(self.names, mean, strict=True)
            }
        return out


def plot_global(importance: dict[str, dict[str, float]], path: str | Path, top: int = 12) -> Path:
    """Stacked bar chart of mean |SHAP| per feature, one segment per attack class."""
    import matplotlib.pyplot as plt

    classes = [c for c in importance if c != "normal"] or list(importance)
    names = list(next(iter(importance.values())))
    total = {n: sum(importance[c][n] for c in classes) for n in names}
    order = sorted(names, key=lambda n: total[n])[-top:]
    fig, ax = plt.subplots(figsize=(8, 0.4 * len(order) + 1.5))
    left = np.zeros(len(order))
    cmap = plt.get_cmap("tab10")
    for i, c in enumerate(classes):
        vals = np.array([importance[c][n] for n in order])
        ax.barh(order, vals, left=left, label=c, color=cmap(i % 10))
        left += vals
    ax.set_xlabel("mean |SHAP value| (margin space)")
    ax.set_title("Global feature importance per attack class (test windows)")
    ax.legend(fontsize=7, loc="lower right")
    fig.tight_layout()
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=120)
    plt.close(fig)
    return out
