"""Generator variants and scheduling edges (the component scenarios exercise these branches)."""

from __future__ import annotations

import random

import pytest

from attacks.config import AttackConfig
from attacks.frames import schedule
from attacks.generators import generate, resolve_phase
from attacks.scenarios import AttackerSpec, PhaseSpec
from dronenet_common import AttackType

CFG = AttackConfig()


def _gen(attack_type: AttackType, params: dict, rate: float = 10.0):  # type: ignore[no-untyped-def]
    phase = PhaseSpec(
        attack_type=attack_type,
        duration_s=1.0,
        target_sys_id=1,
        attacker=AttackerSpec(sys_id=42, port=14999),
        params=params,
        rate_hz=rate,
    )
    return generate(resolve_phase(phase, CFG, "127.0.0.1"), random.Random("s"))


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"message": "rc_override"},
        {"message": "gimbal"},
        {"message": "set_mode"},
        {"command": 209},
        {"source_comp_id": 191},
    ],
)
def test_command_injection_variants_build_valid_frames(params: dict) -> None:  # type: ignore[type-arg]
    packets = _gen(AttackType.COMMAND_INJECTION, params)
    assert packets
    assert all(p.data[0] in (0xFD, 0xFE) for p in packets)


@pytest.mark.parametrize("subtype", ["imu", "alt", "battery"])
def test_telemetry_subtypes_build_valid_frames(subtype: str) -> None:
    packets = _gen(AttackType.TELEMETRY_TAMPERING, {"subtype": subtype})
    assert packets
    assert all(p.data[0] in (0xFD, 0xFE) for p in packets)


def test_flooding_param_request_variant() -> None:
    assert _gen(AttackType.FLOODING, {"message": "param_request_list"}, rate=20.0)


def test_replay_resends_identical_bytes() -> None:
    packets = _gen(AttackType.REPLAY, {"count": 3})
    unique = {p.data for p in packets}
    assert len(unique) <= 3 < len(packets)  # only the captured frames repeat


def test_schedule_zero_rate_is_empty_and_no_jitter_is_periodic() -> None:
    assert list(schedule(0.0, 5.0, random.Random(1))) == []
    offs = list(schedule(10.0, 1.0, random.Random(1), jitter=0.0))
    assert offs == [round(i / 10, 6) for i in range(10)]


def test_a_replays_signal_starts_at_its_first_repeated_frame() -> None:
    """ADR-0017: the first `count` frames are fresh; the replay begins with the first repeat."""
    from attacks.generators import first_malicious_offset

    packets = _gen(AttackType.REPLAY, {"count": 5}, rate=10.0)
    frames = [(p.offset_s, p.data) for p in packets]
    assert len({d for _, d in frames[:5]}) == 5
    assert first_malicious_offset(AttackType.REPLAY, frames) == packets[5].offset_s
    assert first_malicious_offset(AttackType.REPLAY, frames[:5]) is None  # never repeats


def test_every_other_attack_is_malicious_from_its_first_frame() -> None:
    from attacks.generators import first_malicious_offset

    packets = _gen(AttackType.COMMAND_INJECTION, {})
    frames = [(p.offset_s, p.data) for p in reversed(packets)]  # any order
    assert first_malicious_offset(AttackType.COMMAND_INJECTION, frames) == packets[0].offset_s
    assert first_malicious_offset(AttackType.FLOODING, []) is None
