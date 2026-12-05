"""Drone Anatomy data for the API (ADR-0015): live component risk, detection metrics and SHAP.

* **Live risk** of a component = max over its *active* alerts (open, investigating,
  awaiting_approval) of ``score x severity weight``, where the weight is the highest MIL-STD-882E
  severity among the component's catalogued threats of that alert's attack type
  (:meth:`Catalogue.severity_weight`). Levels: high >= 0.75, medium >= 0.4, low > 0.
* **Metrics** come only from the deployed model bundle's ``evaluation.json`` (``ML_MODEL_DIR``):
  the deployed policy's per-class precision/recall/F1/ROC-AUC, the rule-based baseline's F1 on the
  same windows, and per-type run detection rate and latency. A number that is not in the file is
  ``null``; nothing is estimated or hard-coded.
* **SHAP per component**: the bundle's global mean |SHAP| per predicted class, grouped by the
  feature -> component tags in ``dronenet_common.catalogue.FEATURE_COMPONENTS``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dronenet_common import AttackType
from dronenet_common.catalogue import FEATURE_COMPONENTS, Catalogue, shap_by_component

log = logging.getLogger("backend.components")

ACTIVE_STATUSES: tuple[str, ...] = ("open", "investigating", "awaiting_approval")
DEPLOYED_METHOD = "policy"  # the decision policy the inference service runs (Phase 3c)


def risk_level(score: float) -> str:
    if score >= 0.75:
        return "high"
    if score >= 0.4:
        return "medium"
    return "low" if score > 0 else "none"


@dataclass(frozen=True)
class AlertLike:
    alert_id: Any
    attack_type: str
    score: float
    affected_components: list[str]


@dataclass
class Risk:
    score: float = 0.0
    active_alerts: int = 0
    top_alert_id: Any = None
    top_attack_type: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "score": round(self.score, 4),
            "level": risk_level(self.score),
            "active_alerts": self.active_alerts,
            "top_alert_id": self.top_alert_id,
            "top_attack_type": self.top_attack_type,
        }


def live_risk(cat: Catalogue, alerts: Iterable[AlertLike]) -> dict[str, Risk]:
    """Component id -> live risk from the given *active* alerts."""
    out = {cid: Risk() for cid in cat.ids}
    for a in alerts:
        try:
            atype = AttackType(a.attack_type)
        except ValueError:
            continue
        if atype is AttackType.NORMAL:
            continue
        for cid in a.affected_components:
            r = out.get(cid)
            if r is None:
                continue  # an id the catalogue does not know (an older model): ignore
            r.active_alerts += 1
            value = max(0.0, min(1.0, float(a.score))) * cat.severity_weight(cid, atype)
            if value > r.score:
                r.score, r.top_alert_id, r.top_attack_type = value, a.alert_id, atype.value
    return out


# ── evaluation.json ──────────────────────────────────────────────────────────────────────────
_cache: dict[Path, tuple[float, dict[str, Any] | None]] = {}


def load_evaluation(model_dir: str | Path) -> dict[str, Any] | None:
    """The bundle's evaluation.json (re-read when the file changes); None if absent or broken."""
    path = Path(model_dir) / "evaluation.json"
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    hit = _cache.get(path)
    if hit is not None and hit[0] == mtime:
        return hit[1]
    try:
        data = json.loads(path.read_text("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except (OSError, ValueError) as exc:
        log.warning("evaluation unreadable", extra={"path": str(path), "error": str(exc)})
        data = None
    _cache[path] = (mtime, data)
    return data


def _get(d: Any, *keys: str) -> Any:
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def detection_metrics(evaluation: dict[str, Any] | None, attack_type: str) -> dict[str, Any]:
    cls = _get(evaluation, "methods", DEPLOYED_METHOD, "per_class", attack_type)
    lat = _get(evaluation, "latency_ms", DEPLOYED_METHOD, "per_type", attack_type)
    support = _num(_get(cls, "support"))
    return {
        "attack_type": attack_type,
        "precision": _num(_get(cls, "precision")),
        "recall": _num(_get(cls, "recall")),
        "f1": _num(_get(cls, "f1")),
        "roc_auc": _num(_get(cls, "roc_auc")),
        "support": None if support is None else int(support),
        "baseline_f1": _num(
            _get(evaluation, "methods", "baseline", "per_class", attack_type, "f1")
        ),
        "detection_rate": _num(_get(lat, "detection_rate")),
        "latency_p50_ms": _num(_get(lat, "p50_ms")),
        "latency_p95_ms": _num(_get(lat, "p95_ms")),
    }


def component_attack_types(cat: Catalogue, component_id: str) -> list[str]:
    """Attack types of the component's simulated threats, in catalogue order, once each."""
    comp = cat.get(component_id)
    seen: list[str] = []
    for t in comp.threats if comp else ():
        if t.simulated and t.attack_type is not None and t.attack_type.value not in seen:
            seen.append(t.attack_type.value)
    return seen


def component_metrics(
    cat: Catalogue, component_id: str, evaluation: dict[str, Any] | None
) -> dict[str, Any]:
    return {
        "model_version": _get(evaluation, "model_version"),
        "synthetic": _get(evaluation, "synthetic"),
        "false_alarms_per_hour": _num(
            _get(evaluation, "false_alarms", DEPLOYED_METHOD, "per_hour")
        ),
        "per_type": [
            detection_metrics(evaluation, t) for t in component_attack_types(cat, component_id)
        ],
    }


def component_shap(
    cat: Catalogue, component_id: str, evaluation: dict[str, Any] | None
) -> dict[str, Any]:
    glob = _get(evaluation, "shap_global")
    glob = glob if isinstance(glob, dict) else {}
    by_component: dict[str, dict[str, float]] = {}
    share: dict[str, float] = {}
    features: list[dict[str, Any]] = []
    for atype, values in glob.items():
        if atype not in {t.value for t in AttackType} or not isinstance(values, dict):
            continue
        pairs = [(f, float(v)) for f, v in values.items() if _num(v) is not None]
        grouped = shap_by_component(pairs)
        by_component[atype] = {c: round(v, 5) for c, v in grouped.items()}
        total = sum(grouped.values())
        if total > 0 and component_id in grouped:
            share[atype] = round(grouped[component_id] / total, 4)
        for f, v in pairs:
            tags = FEATURE_COMPONENTS.get(f, ())
            if component_id in tags:
                features.append(
                    {"feature": f, "attack_type": atype, "value": v, "components": list(tags)}
                )
    features.sort(key=lambda x: (-x["value"], x["attack_type"], x["feature"]))
    return {
        "component_id": component_id,
        "model_version": _get(evaluation, "model_version"),
        "share": share,
        "features": features,
        "by_component": by_component,
    }
