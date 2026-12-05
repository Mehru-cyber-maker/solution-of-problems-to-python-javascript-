"""Physics-consistency checks for drone telemetry (docs/drone-anatomy.md §4, ADR-0015).

Each check compares two things the drone reports that physics ties together, and returns a
residual: how far apart they are, beyond what normal sensor error explains. Today the residuals
drive the fast-path rule ``telemetry_physics`` (``ml.rules``). In Phase 9 they become model
features, in the same retrain as the other detection fixes; until then the model's inputs
(:data:`dronenet_common.features.FEATURE_NAMES`) are unchanged.

- ``baro_gps_alt_residual`` (m): |VFR_HUD.alt - GLOBAL_POSITION_INT altitude|, in metres.
  MAVLink defines VFR_HUD.alt as above mean sea level, but autopilots and recordings differ (some
  report it above home), so the residual is the smaller distance to GLOBAL_POSITION_INT ``alt``
  (AMSL, mm) or ``relative_alt`` (above home, mm). Either way a real drone agrees within metres.
- ``attitude_rate_residual`` (rad): the change in roll or pitch between two ATTITUDE messages minus
  what the reported body rates explain over the time between them (trapezoidal integration); the
  larger of the two axes.
- ``battery_discharge_residual`` (mV/s): how fast the pack voltage moved between two battery
  reports beyond the rate the throttle explains. A LiPo under load sags by at most a few hundred
  mV/s.

Pure functions, no state: ``ml.rules`` keeps the previous sample per drone and calls them.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

PHYSICS_RESIDUALS: tuple[str, ...] = (
    "baro_gps_alt_residual",
    "attitude_rate_residual",
    "battery_discharge_residual",
)

#: Message types each residual reads (the evidence an alert cites).
ALTITUDE_MESSAGES = frozenset({"VFR_HUD", "GLOBAL_POSITION_INT"})
ATTITUDE_MESSAGES = frozenset({"ATTITUDE"})
BATTERY_MESSAGES = frozenset({"BATTERY_STATUS", "SYS_STATUS"})


@dataclass(frozen=True)
class PhysicsLimits:
    """Residuals above these are physically implausible (thresholds, not model weights)."""

    baro_gps_alt_m: float = 30.0  # baro drift + GPS vertical error stay well inside 30 m
    attitude_rad: float = 0.5  # ~29 degrees unexplained by the measured rates
    battery_mv_per_s: float = 500.0  # beyond the allowance below
    max_dt_s: float = 1.0  # samples further apart than this are not compared
    battery_max_dt_s: float = 5.0  # battery reports are ~1 Hz
    battery_min_dt_s: float = 1.0  # floor: two reports close together cannot inflate the rate
    # Allowance for a real pack: sag up to base + per_throttle * throttle_fraction mV/s.
    battery_base_mv_per_s: float = 50.0
    battery_per_throttle_mv_per_s: float = 200.0


DEFAULT_LIMITS = PhysicsLimits()


def _num(payload: Mapping[str, Any], key: str) -> float | None:
    v = payload.get(key)
    if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
        return None
    return float(v)


def baro_gps_alt_residual(
    vfr_alt_m: float, gpi_alt_mm: float, gpi_relative_alt_mm: float | None = None
) -> float:
    """Metres between the VFR_HUD altitude and the closer GLOBAL_POSITION_INT altitude."""
    out = abs(vfr_alt_m - gpi_alt_mm / 1000.0)
    if gpi_relative_alt_mm is not None:
        out = min(out, abs(vfr_alt_m - gpi_relative_alt_mm / 1000.0))
    return out


def _wrap(angle: float) -> float:
    """Angle difference wrapped into [-pi, pi]."""
    return (angle + math.pi) % (2 * math.pi) - math.pi


def attitude_rate_residual(
    prev: Mapping[str, Any], cur: Mapping[str, Any], dt: float
) -> float | None:
    """Radians of roll/pitch change not explained by the reported rates; None if not comparable."""
    out = 0.0
    for angle, rate in (("roll", "rollspeed"), ("pitch", "pitchspeed")):
        a0, a1 = _num(prev, angle), _num(cur, angle)
        r0, r1 = _num(prev, rate), _num(cur, rate)
        if None in (a0, a1, r0, r1):
            return None
        predicted = (r0 + r1) / 2.0 * dt  # type: ignore[operator]
        out = max(out, abs(_wrap(a1 - a0 - predicted)))  # type: ignore[operator]
    return out


def battery_millivolts(msg_type: str, payload: Mapping[str, Any]) -> float | None:
    """Pack voltage (mV): BATTERY_STATUS cells summed, or SYS_STATUS voltage_battery."""
    if msg_type == "SYS_STATUS":
        v = _num(payload, "voltage_battery")
        return v if v is not None and 0 < v < 65535 else None
    cells = payload.get("voltages")
    if not isinstance(cells, list):
        return None
    vals = [
        float(c)
        for c in cells
        if isinstance(c, int | float) and not isinstance(c, bool) and 0 < c < 65535
    ]
    return sum(vals) if vals else None


def battery_discharge_residual(
    prev_mv: float,
    cur_mv: float,
    dt: float,
    throttle_pct: float | None,
    limits: PhysicsLimits = DEFAULT_LIMITS,
) -> float:
    """mV/s of voltage change beyond what the throttle explains (0 when within the allowance).

    ``dt`` is floored at ``limits.battery_min_dt_s``: voltage is filtered and reported about once
    a second, so two reports a few milliseconds apart say nothing about a faster discharge.
    """
    if dt < 0:
        return 0.0
    rate = abs(cur_mv - prev_mv) / max(dt, limits.battery_min_dt_s)
    throttle = min(max((throttle_pct or 0.0) / 100.0, 0.0), 1.0)
    allowance = limits.battery_base_mv_per_s + limits.battery_per_throttle_mv_per_s * throttle
    return max(0.0, rate - allowance)
