"""Config: injection port map (ADR-0003) and env parsing."""

from __future__ import annotations

import pytest

from attacks.config import AttackConfig, PreludeMode, Role
from attacks.sender import ports_in_use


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
            "ATTACK_ALLOWED_CIDR": "172.30.0.0/16, 192.168.48.0/20",
        }
    )
    assert cfg.max_rate_hz == 75.0
    assert cfg.max_duration_s == 30.0
    assert cfg.drones == 2
    assert cfg.extra_allowed_cidr == ("172.30.0.0/16", "192.168.48.0/20")


def test_prelude_mode_from_env_defaults_to_auto_and_rejects_unknown_values() -> None:
    assert AttackConfig.from_env({}).prelude_mode is PreludeMode.AUTO
    assert AttackConfig.from_env({"ATTACK_PRELUDE_MODE": " Live "}).prelude_mode is PreludeMode.LIVE
    with pytest.raises(ValueError, match="sometimes"):
        AttackConfig.from_env({"ATTACK_PRELUDE_MODE": "sometimes"})


def test_legitimate_ports_are_every_drone_port_then_the_gcs_port() -> None:
    assert AttackConfig(drones=3).legitimate_ports() == [14580, 14581, 14582, 14550]


def test_ports_in_use_sees_a_wildcard_bind_and_keeps_nothing_bound() -> None:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as qgc:
        qgc.bind(("0.0.0.0", 0))  # noqa: S104 - how QGroundControl / PX4 hold their port
        held_port = qgc.getsockname()[1]
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tmp:
            tmp.bind(("127.0.0.1", 0))
            free_port = tmp.getsockname()[1]
        assert ports_in_use("127.0.0.1", [held_port, free_port]) == [held_port]
    # the probe released free_port again
    assert ports_in_use("127.0.0.1", [free_port]) == []
