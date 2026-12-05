"""The component catalogue for the Drone Anatomy page (``components.yaml``, docs/drone-anatomy.md).

Every entry is validated against ``contracts/component.schema.json`` and the :class:`Component`
model when it is loaded, so a broken catalogue fails at start-up and in tests, never on a page.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from functools import cache
from importlib import resources
from pathlib import PurePosixPath
from typing import Any

import yaml

from dronenet_common.enums import AttackType, Severity
from dronenet_common.models import Component, Threat
from dronenet_common.schemas import validate

__all__ = [
    "FEATURE_COMPONENTS",
    "SEVERITY_WEIGHT",
    "Catalogue",
    "catalogue_data",
    "load_catalogue",
    "scenario_id",
    "shap_by_component",
]

#: Weight of a MIL-STD-882E severity in the live component risk (docs/drone-anatomy.md §4).
SEVERITY_WEIGHT: dict[Severity, float] = {
    Severity.CATASTROPHIC: 1.0,
    Severity.CRITICAL: 0.75,
    Severity.MARGINAL: 0.5,
    Severity.NEGLIGIBLE: 0.25,
}


#: Which hardware components each detection feature is evidence about. Link-level features (rate,
#: timing, sizes, sequence numbers) describe the telemetry link; sender identity and commands
#: describe what reaches the flight controller; the physics residuals name the sensor they check.
FEATURE_COMPONENTS: dict[str, tuple[str, ...]] = {
    "msg_rate": ("cmp_telemetry",),
    "size_mean": ("cmp_telemetry",),
    "size_std": ("cmp_telemetry",),
    "iat_mean": ("cmp_telemetry",),
    "iat_std": ("cmp_telemetry",),
    "iat_min": ("cmp_telemetry",),
    "seq_gap_count": ("cmp_telemetry",),
    "seq_repeat_count": ("cmp_telemetry",),
    "seq_backwards_count": ("cmp_telemetry",),
    "unknown_sys_id_count": ("cmp_telemetry", "cmp_fc"),
    "unknown_endpoint_count": ("cmp_telemetry", "cmp_fc"),
    "endpoints_per_sysid_max": ("cmp_telemetry", "cmp_fc"),
    "unsigned_command_count": ("cmp_fc",),
    "command_ratio": ("cmp_fc",),
    "unknown_param_write_count": ("cmp_fc",),
    "unknown_mission_write_count": ("cmp_mission",),
    "duplicate_frame_count": ("cmp_fc", "cmp_telemetry"),
    "time_boot_regressions": ("cmp_fc", "cmp_telemetry"),
    "gps_max_speed": ("cmp_gnss",),
    "gps_max_accel": ("cmp_gnss",),
    "gps_max_residual": ("cmp_gnss",),
    "baro_gps_alt_residual": ("cmp_baro", "cmp_gnss"),
    "attitude_rate_residual": ("cmp_imu",),
    "battery_discharge_residual": ("cmp_battery",),
}


def shap_by_component(contributions: Iterable[tuple[str, float]]) -> dict[str, float]:
    """SHAP contributions grouped by component: |value| split equally across a feature's tags.

    Works for one alert's ``shap_top_features`` and for a class's global mean |SHAP| alike.
    Features with no tag are ignored. Components come out largest first.
    """
    out: dict[str, float] = {}
    for feature, value in contributions:
        tags = FEATURE_COMPONENTS.get(feature, ())
        for c in tags:
            out[c] = out.get(c, 0.0) + abs(float(value)) / len(tags)
    return dict(sorted(out.items(), key=lambda kv: (-kv[1], kv[0])))


def scenario_id(path: str) -> str:
    """``scenarios/gps_tampering.yaml`` -> ``gps_tampering`` (the ID the demo endpoint takes)."""
    return PurePosixPath(path).stem


@dataclass(frozen=True)
class Catalogue:
    components: tuple[Component, ...]

    def __iter__(self) -> Iterator[Component]:
        return iter(self.components)

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(c.id for c in self.components)

    def get(self, component_id: str) -> Component | None:
        return next((c for c in self.components if c.id == component_id), None)

    def threats(self) -> Iterator[tuple[Component, Threat]]:
        for c in self.components:
            for t in c.threats:
                yield c, t

    def scenarios(self) -> dict[str, str]:
        """Demo scenario ID -> scenario file, for simulated threats only."""
        return {
            scenario_id(t.scenario): t.scenario
            for _, t in self.threats()
            if t.simulated and t.scenario is not None
        }

    def severity_weight(self, component_id: str, attack_type: AttackType | str) -> float:
        """The highest severity weight among this component's threats of that attack type.

        An alert type the component lists no threat for (e.g. the evidence mapped it there) counts
        as
        severity II, the catalogue's most common rating.
        """
        comp = self.get(component_id)
        atype = AttackType(attack_type)
        weights = [
            SEVERITY_WEIGHT[t.severity]
            for t in (comp.threats if comp else ())
            if t.attack_type == atype
        ]
        return max(weights, default=SEVERITY_WEIGHT[Severity.CRITICAL])


@cache
def catalogue_data() -> dict[str, Any]:
    """The raw YAML document."""
    text = resources.files("dronenet_common").joinpath("components.yaml").read_text("utf-8")
    data = yaml.safe_load(text)
    if not isinstance(data, dict) or not isinstance(data.get("components"), list):
        raise ValueError("components.yaml must have a 'components' list")
    return data


@cache
def load_catalogue() -> Catalogue:
    """Validated catalogue (schema + model + cross-entry checks)."""
    data = catalogue_data()
    comps: list[Component] = []
    for raw in data["components"]:
        entry = {"schema_version": data.get("schema_version", 1), **raw}
        validate("component", entry)
        comps.append(Component.model_validate(entry))
    _check(comps)
    return Catalogue(tuple(comps))


def _check(comps: list[Component]) -> None:
    ids = [c.id for c in comps]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate component id in components.yaml")
    for c in comps:
        if c.mesh_node != c.id:
            raise ValueError(f"{c.id}: mesh_node must equal the component id")
    threat_ids = [t.threat_id for c in comps for t in c.threats]
    if len(set(threat_ids)) != len(threat_ids):
        raise ValueError("duplicate threat_id in components.yaml")
