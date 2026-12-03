"""Scenarios (FR-8, FR-9): every file is valid, and each attack runs against a fake local SITL."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.conftest import free_udp_ports, read_labels

from attacks.config import AttackConfig
from attacks.runner import ScenarioRunner
from attacks.scenarios import AttackerSpec, PhaseSpec, Scenario, load_scenario
from attacks.sender import UdpSender
from dronenet_common import AttackType

ROOT = Path(__file__).resolve().parents[2]
SCENARIO_FILES = sorted((ROOT / "scenarios").glob("*.yaml"))
CORE_TYPES = [
    AttackType.COMMAND_INJECTION,
    AttackType.REPLAY,
    AttackType.FLOODING,
    AttackType.SPOOFED_SYSID,
    AttackType.GPS_TAMPERING,
    AttackType.PARAM_TAMPERING,
    AttackType.MISSION_TAMPERING,
    AttackType.TELEMETRY_TAMPERING,
]


def test_scenarios_directory_covers_every_core_type() -> None:
    present = {load_scenario(f).phases[0].attack_type for f in SCENARIO_FILES}
    assert set(CORE_TYPES) <= present


@pytest.mark.parametrize("path", SCENARIO_FILES, ids=lambda p: p.stem)
def test_every_scenario_file_is_valid(path: Path) -> None:
    scenario = load_scenario(path)
    assert scenario.scenario_id == path.stem
    assert scenario.phases


def _one_phase_config() -> tuple[AttackConfig, int]:
    # One drone; pick free ports for both injection sides so a FakeSitl can bind the destination.
    listen, gcs_side = free_udp_ports(2)
    cfg = AttackConfig(drones=1, listen_base_port=listen, gcs_side_base_port=gcs_side)
    return cfg, 1


@pytest.mark.parametrize("attack_type", CORE_TYPES, ids=lambda a: a.value)
def test_each_attack_reaches_a_fake_sitl_and_pairs_labels(  # type: ignore[no-untyped-def]
    attack_type, redis, fast_clock, fake_sitl
) -> None:
    cfg, target = _one_phase_config()
    scenario = Scenario(
        scenario_id="t",
        seed=3,
        phases=[
            PhaseSpec(
                attack_type=attack_type,
                duration_s=1.0,
                target_sys_id=target,
                attacker=AttackerSpec(sys_id=42, port=free_udp_ports(1)[0]),
            )
        ],
    )
    from attacks.generators import DEFAULT_ROLE

    dest_port = cfg.dest_port(DEFAULT_ROLE[attack_type], target)
    sitl = fake_sitl(dest_port)
    runner = ScenarioRunner(
        cfg, redis, UdpSender(cfg.host), sleeper=fast_clock.sleep, clock=fast_clock.now
    )
    try:
        stats = runner.run(scenario)
    finally:
        runner.sender.close()
    received = sitl.drain()
    assert received, f"{attack_type.value} sent nothing to the fake SITL"
    # the datagrams are real MAVLink frames
    assert all(data[0] in (0xFD, 0xFE) for data in received)
    assert stats.attack_packets[attack_type.value] >= 1
    labels = read_labels(redis)
    assert [lbl.phase.value for lbl in labels] == ["start", "end"]
    assert labels[0].attack_type == attack_type


def test_component_scenarios_map_to_the_expected_core_type() -> None:
    expected = {
        "rc_override": AttackType.COMMAND_INJECTION,
        "motor_test": AttackType.COMMAND_INJECTION,
        "companion_injection": AttackType.COMMAND_INJECTION,
        "gimbal_injection": AttackType.COMMAND_INJECTION,
        "geofence_disable": AttackType.PARAM_TAMPERING,
        "telemetry_tampering_imu": AttackType.TELEMETRY_TAMPERING,
        "telemetry_tampering_alt": AttackType.TELEMETRY_TAMPERING,
        "telemetry_tampering_battery": AttackType.TELEMETRY_TAMPERING,
    }
    for name, attack_type in expected.items():
        scenario = load_scenario(ROOT / "scenarios" / f"{name}.yaml")
        assert scenario.phases[0].attack_type == attack_type


def test_invalid_scenarios_are_rejected(tmp_path: Path) -> None:
    from pydantic import ValidationError

    bad_type = tmp_path / "a.yaml"
    bad_type.write_text(
        "scenario_id: a\nphases:\n  - attack_type: normal\n    duration_s: 1\n"
        "    target_sys_id: 1\n    attacker: {sys_id: 1, port: 1}\n"
    )
    with pytest.raises(ValidationError):
        load_scenario(bad_type)

    extra = tmp_path / "b.yaml"
    extra.write_text(
        "scenario_id: b\nnope: 1\nphases:\n  - attack_type: flooding\n    duration_s: 1\n"
        "    target_sys_id: 1\n    attacker: {sys_id: 1, port: 1}\n"
    )
    with pytest.raises(ValidationError):
        load_scenario(extra)

    empty = tmp_path / "c.yaml"
    empty.write_text("scenario_id: c\nphases: []\n")
    with pytest.raises(ValidationError):
        load_scenario(empty)
