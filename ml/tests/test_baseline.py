"""FR-18: the rule-based baseline applies fixed physical/protocol limits to the window features."""

from __future__ import annotations

import pytest

from dronenet_common import AttackType
from dronenet_common.features import FEATURE_NAMES
from ml.dataset import Dataset
from ml.rules import BaselineThresholds, baseline_predict


def _quiet(**overrides: float) -> dict[str, float]:
    f = dict.fromkeys(FEATURE_NAMES, 0.0)
    f.update(msg_rate=28.0, iat_mean=0.035, iat_min=0.001, endpoints_per_sysid_max=1.0)
    f.update(overrides)
    return f


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({}, AttackType.NORMAL),
        ({"gps_max_speed": 120.0}, AttackType.GPS_TAMPERING),
        ({"gps_max_accel": 50.0}, AttackType.GPS_TAMPERING),
        ({"duplicate_frame_count": 3.0}, AttackType.REPLAY),
        ({"time_boot_regressions": 1.0}, AttackType.REPLAY),
        ({"msg_rate": 180.0}, AttackType.FLOODING),
        (
            {"unsigned_command_count": 2.0, "unknown_sys_id_count": 2.0},
            AttackType.COMMAND_INJECTION,
        ),
        (
            {"unsigned_command_count": 1.0, "unknown_endpoint_count": 1.0},
            AttackType.COMMAND_INJECTION,
        ),
        ({"endpoints_per_sysid_max": 2.0}, AttackType.SPOOFED_SYSID),
        # a legitimate GCS command (known sys_id and endpoint) is not an attack
        ({"unsigned_command_count": 1.0, "command_ratio": 0.03}, AttackType.NORMAL),
        # a normal multirotor at 10 m/s is below the physical limit
        ({"gps_max_speed": 10.0, "gps_max_accel": 3.0}, AttackType.NORMAL),
    ],
)
def test_rules(overrides: dict[str, float], expected: AttackType) -> None:
    assert baseline_predict(_quiet(**overrides)) == expected


def test_thresholds_are_configurable() -> None:
    f = _quiet(msg_rate=120.0)
    assert baseline_predict(f) == AttackType.NORMAL
    assert baseline_predict(f, BaselineThresholds(flood_rate=100.0)) == AttackType.FLOODING


def test_baseline_cannot_name_the_tampering_classes(mini_dataset: Dataset) -> None:
    """Documented limitation: no rule distinguishes param/mission/telemetry tampering."""
    preds = {baseline_predict(r).value for _, r in mini_dataset.features.iterrows()}
    assert preds <= {
        "normal",
        "gps_tampering",
        "replay",
        "flooding",
        "command_injection",
        "spoofed_sysid",
    }
