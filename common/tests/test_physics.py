"""Physics-consistency residuals (docs/drone-anatomy.md §4)."""

from __future__ import annotations

import math

import pytest

from dronenet_common.physics import (
    DEFAULT_LIMITS,
    attitude_rate_residual,
    baro_gps_alt_residual,
    battery_discharge_residual,
    battery_millivolts,
)


def test_altitude_agrees_in_normal_flight_and_not_when_tampered() -> None:
    assert baro_gps_alt_residual(20.0, 20_000) == 0.0
    assert baro_gps_alt_residual(23.0, 20_000) < DEFAULT_LIMITS.baro_gps_alt_m
    assert baro_gps_alt_residual(500.0, 20_000) == pytest.approx(480.0)


def test_altitude_accepts_either_vfr_hud_convention() -> None:
    # VFR_HUD above home (54 m) against GLOBAL_POSITION_INT 542 m AMSL / 54 m above home.
    assert baro_gps_alt_residual(54.2, 542_242, 54_242) < 0.1
    assert baro_gps_alt_residual(542.0, 542_242, 54_242) < 0.5
    assert baro_gps_alt_residual(300.0, 542_242, 54_242) > DEFAULT_LIMITS.baro_gps_alt_m


def test_attitude_change_explained_by_rates() -> None:
    prev = {"roll": 0.0, "pitch": 0.0, "rollspeed": 1.0, "pitchspeed": 0.0}
    cur = {"roll": 0.1, "pitch": 0.0, "rollspeed": 1.0, "pitchspeed": 0.0}
    assert attitude_rate_residual(prev, cur, 0.1) == pytest.approx(0.0, abs=1e-9)
    # A jump to 1.5 rad with zero rates: the injected ATTITUDE frame.
    fake = {"roll": 1.5, "pitch": 0.0, "rollspeed": 0.0, "pitchspeed": 0.0}
    still = {"roll": 0.02, "pitch": 0.01, "rollspeed": 0.0, "pitchspeed": 0.0}
    assert attitude_rate_residual(still, fake, 0.1) > DEFAULT_LIMITS.attitude_rad
    # Wrapping: +pi to -pi is no change.
    a = {"roll": math.pi - 0.01, "pitch": 0.0, "rollspeed": 0.0, "pitchspeed": 0.0}
    b = {"roll": -math.pi + 0.01, "pitch": 0.0, "rollspeed": 0.0, "pitchspeed": 0.0}
    assert attitude_rate_residual(a, b, 0.1) == pytest.approx(0.02, abs=1e-6)
    assert attitude_rate_residual({"roll": 0.1}, still, 0.1) is None
    assert attitude_rate_residual({**still, "roll": float("nan")}, still, 0.1) is None


def test_battery_voltage_from_either_message() -> None:
    assert battery_millivolts("BATTERY_STATUS", {"voltages": [12300] + [65535] * 9}) == 12300
    assert battery_millivolts("BATTERY_STATUS", {"voltages": [3700, 3700, 3700, 3700]}) == 14800
    assert battery_millivolts("SYS_STATUS", {"voltage_battery": 12300}) == 12300
    assert battery_millivolts("SYS_STATUS", {"voltage_battery": 65535}) is None
    assert battery_millivolts("BATTERY_STATUS", {"voltages": "x"}) is None


def test_battery_discharge_beyond_what_throttle_explains() -> None:
    assert battery_discharge_residual(12300, 12300, 1.0, 55) == 0.0
    assert battery_discharge_residual(12300, 12200, 1.0, 55) == 0.0  # 100 mV/s sag at 55 % is fine
    fake = battery_discharge_residual(12300, 3000, 1.0, 55)
    assert fake > DEFAULT_LIMITS.battery_mv_per_s
    assert battery_discharge_residual(12300, 12000, 1.0, None) == 250.0
    assert battery_discharge_residual(12300, 3000, -1.0, 55) == 0.0  # out of order: not compared


def test_battery_reports_close_together_do_not_inflate_the_rate() -> None:
    # 100 mV apart 10 ms apart is 10 V/s on paper; floored at 1 s it is ordinary sag.
    assert battery_discharge_residual(12300, 12200, 0.01, 55) == 0.0
    assert battery_discharge_residual(12300, 12200, 0.0, 55) == 0.0
    # A fake pack voltage is still caught however close the reports are.
    assert battery_discharge_residual(12300, 3000, 0.0, 55) > DEFAULT_LIMITS.battery_mv_per_s
