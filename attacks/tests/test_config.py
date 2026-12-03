"""Config: injection port map (ADR-0003) and env parsing."""

from __future__ import annotations

import pytest

from attacks.config import AttackConfig, Role


def test_dest_and_source_ports_follow_the_sensor_map() -> None:
    cfg = AttackConfig(drones=3)
    # pose as GCS -> proxy GCS-side port reaches the drone;
    # pose as drone -> proxy drone-side port reaches the GCS
    assert cfg.dest_port(Role.AS_GCS, 1) == 14560
    assert cfg.dest_port(Role.AS_GCS, 3) == 14562
    assert cfg.dest_port(Role.AS_DRONE, 1) == 14540
    assert cfg.dest_port(Role.AS_DRONE, 2) == 14541
    # legitimate source ports are the real GCS and drone ports
    assert cfg.legitimate_src_port(Role.AS_GCS, 2) == 14550
    assert cfg.legitimate_src_port(Role.AS_DRONE, 2) == 14581


def test_target_outside_the_fleet_is_rejected() -> None:
    cfg = AttackConfig(drones=3)
    with pytest.raises(ValueError, match="not one of"):
        cfg.dest_port(Role.AS_GCS, 4)


def test_from_env_reads_caps_and_ports() -> None:
    cfg = AttackConfig.from_env(
        {
            "ATTACK_MAX_RATE_HZ": "75",
            "ATTACK_MAX_DURATION_S": "30",
            "SENSOR_DRONES": "2",
            "ATTACK_ALLOWED_CIDR": "10.0.0.0/8, 192.168.0.0/16",
        }
    )
    assert cfg.max_rate_hz == 75.0
    assert cfg.max_duration_s == 30.0
    assert cfg.drones == 2
    assert cfg.extra_allowed_cidr == ("10.0.0.0/8", "192.168.0.0/16")
