"""Rate/duration caps (FR-12, NFR-21): a scenario can never exceed the configured hard caps."""

from __future__ import annotations

from attacks.config import AttackConfig, Role
from attacks.generators import DEFAULT_RATE_HZ, resolve_phase
from attacks.scenarios import AttackerSpec, PhaseSpec
from dronenet_common import AttackType

CAPPED = AttackConfig(max_rate_hz=50.0, max_duration_s=8.0)


def _phase(**kw: object) -> PhaseSpec:
    base = {
        "attack_type": AttackType.FLOODING,
        "duration_s": 1000.0,
        "target_sys_id": 1,
        "attacker": AttackerSpec(sys_id=42, port=14999),
    }
    base.update(kw)
    return PhaseSpec(**base)  # type: ignore[arg-type]


def test_rate_and_duration_are_clamped_to_the_caps() -> None:
    eff = resolve_phase(_phase(rate_hz=5000.0, duration_s=1000.0), CAPPED, "127.0.0.1")
    assert eff.rate_hz == 50.0
    assert eff.duration_s == 8.0


def test_values_under_the_caps_are_left_alone() -> None:
    eff = resolve_phase(_phase(rate_hz=20.0, duration_s=5.0), CAPPED, "127.0.0.1")
    assert eff.rate_hz == 20.0
    assert eff.duration_s == 5.0


def test_defaults_are_used_when_the_scenario_omits_rate() -> None:
    eff = resolve_phase(
        _phase(attack_type=AttackType.COMMAND_INJECTION, duration_s=3.0), CAPPED, "127.0.0.1"
    )
    assert eff.rate_hz == DEFAULT_RATE_HZ[AttackType.COMMAND_INJECTION]


def test_default_role_resolves_and_can_be_overridden() -> None:
    telemetry = resolve_phase(
        _phase(attack_type=AttackType.TELEMETRY_TAMPERING, duration_s=1.0), CAPPED, "127.0.0.1"
    )
    assert telemetry.role == Role.AS_DRONE
    forced = resolve_phase(
        _phase(attack_type=AttackType.TELEMETRY_TAMPERING, duration_s=1.0, role=Role.AS_GCS),
        CAPPED,
        "127.0.0.1",
    )
    assert forced.role == Role.AS_GCS
