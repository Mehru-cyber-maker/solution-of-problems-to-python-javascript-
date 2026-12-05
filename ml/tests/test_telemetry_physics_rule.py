"""Fast-path rule (c) ``telemetry_physics`` (ADR-0015): telemetry that contradicts itself."""

from __future__ import annotations

from typing import Any

from tests.conftest import MINI_CFG, msg

from dronenet_common import AttackType
from ml.io import Msg
from ml.rules import FastPathRules

DRONE = 14580  # a known drone endpoint
EVIL = 14975


def _rules() -> FastPathRules:
    return FastPathRules(MINI_CFG.known_sys_ids, MINI_CFG.known_endpoints, MINI_CFG.drone_sys_ids)


def att(ts: float, roll: float, rate: float = 0.0, port: int = DRONE, **kw: Any) -> Msg:
    payload = {"roll": roll, "pitch": 0.0, "yaw": 0.0, "rollspeed": rate, "pitchspeed": 0.0}
    return msg(ts, port=port, msg_type="ATTITUDE", payload=payload, **kw)


def vfr(ts: float, alt: float, port: int = DRONE, throttle: int = 55) -> Msg:
    return msg(ts, port=port, msg_type="VFR_HUD", payload={"alt": alt, "throttle": throttle})


def gpi(ts: float, alt_mm: int, port: int = DRONE) -> Msg:
    payload = {"alt": alt_mm, "relative_alt": alt_mm, "lat": 473977000, "lon": 85456000}
    return msg(ts, port=port, msg_type="GLOBAL_POSITION_INT", payload=payload)


def sys_status(ts: float, mv: int, port: int = DRONE) -> Msg:
    return msg(ts, port=port, msg_type="SYS_STATUS", payload={"voltage_battery": mv})


def physics_hits(r: FastPathRules, msgs: list[Msg]) -> list[Any]:
    return [h for m in msgs for h in r.check(m) if h.rule == "telemetry_physics"]


def test_consistent_flight_never_fires() -> None:
    r = _rules()
    stream: list[Msg] = []
    for k in range(50):
        t = 10.0 + k * 0.1
        stream.append(att(t, 0.01 * k, rate=0.1))  # roll follows the rate
        if k % 2 == 0:
            stream += [vfr(t + 0.01, 20.0 + 0.1 * k), gpi(t + 0.02, int((20.0 + 0.1 * k) * 1000))]
        if k % 10 == 0:
            stream.append(sys_status(t + 0.03, 12300 - 10 * k))  # slow sag
    assert physics_hits(r, stream) == []


def test_fake_attitude_from_an_unknown_endpoint_fires_on_the_attacker() -> None:
    r = _rules()
    hits = physics_hits(r, [att(10.0, 0.0), att(10.1, 0.0), att(10.15, 1.5, port=EVIL)])
    assert len(hits) == 1
    h = hits[0]
    assert h.attack_type == AttackType.TELEMETRY_TAMPERING
    assert h.endpoint == ("127.0.0.1", EVIL)
    assert h.ts == 10.15
    assert all(e.src_port == EVIL for e in h.evidence)
    assert h.model_version == "rule-telemetry_physics"


def test_the_suspect_is_the_unknown_sender_even_when_the_drone_speaks_last() -> None:
    r = _rules()
    r.enabled["telemetry_physics"] = False  # first fake not alerted: the drone's next one is
    physics_hits(r, [att(10.0, 0.0), att(10.05, 1.5, port=EVIL)])
    r.enabled["telemetry_physics"] = True
    hits = physics_hits(r, [att(10.1, 0.0)])
    assert [h.endpoint for h in hits] == [("127.0.0.1", EVIL)]
    assert hits[0].evidence[-1].src_port == EVIL


def test_fake_altitude_fires_as_telemetry_and_fake_position_as_gps() -> None:
    r = _rules()
    alt = physics_hits(r, [gpi(10.0, 20_000), vfr(10.2, 500.0, port=EVIL)])
    assert [(h.attack_type, h.endpoint[1]) for h in alt] == [(AttackType.TELEMETRY_TAMPERING, EVIL)]
    r = _rules()
    pos = physics_hits(r, [vfr(10.0, 20.0), gpi(10.2, 400_000, port=EVIL + 1)])
    assert [(h.attack_type, h.endpoint[1]) for h in pos] == [(AttackType.GPS_TAMPERING, EVIL + 1)]


def test_either_altitude_convention_is_consistent() -> None:
    # VFR_HUD above home while GLOBAL_POSITION_INT carries AMSL and relative altitude.
    r = _rules()
    payload = {"alt": 542_242, "relative_alt": 54_242}
    stream = [
        msg(10.0, msg_type="GLOBAL_POSITION_INT", payload=payload),
        vfr(10.1, 54.2),
        vfr(10.2, 542.0),
    ]
    assert physics_hits(r, stream) == []


def test_fake_battery_voltage_fires() -> None:
    r = _rules()
    hits = physics_hits(r, [vfr(9.9, 20.0), sys_status(10.0, 12300), sys_status(10.01, 3000, EVIL)])
    assert [(h.attack_type, h.endpoint[1]) for h in hits] == [
        (AttackType.TELEMETRY_TAMPERING, EVIL)
    ]


def test_samples_too_far_apart_are_not_compared() -> None:
    r = _rules()
    assert physics_hits(r, [att(10.0, 0.0), att(12.0, 1.5, port=EVIL)]) == []
    assert physics_hits(r, [gpi(10.0, 20_000), vfr(12.0, 500.0, port=EVIL)]) == []
    assert physics_hits(r, [sys_status(10.0, 12300), sys_status(20.0, 3000, EVIL)]) == []


def test_replayed_frames_and_other_sys_ids_are_skipped() -> None:
    r = _rules()
    real = att(10.0, 0.0, raw_hex="aa01")
    jump = att(10.1, 1.5, raw_hex="aa02")
    again = att(10.2, 0.0, raw_hex="aa01")  # a replay of the first frame
    assert len(physics_hits(r, [real, jump])) == 1
    r = _rules()
    r.check(real)
    assert physics_hits(r, [again]) == []  # repeats are replay's business, not physics
    r = _rules()
    assert physics_hits(r, [att(10.0, 0.0, sys_id=42), att(10.1, 1.5, sys_id=42)]) == []


def test_cooldown_and_switch() -> None:
    r = _rules()
    stream = [
        att(10.0 + k * 0.1, 1.5 * (k % 2), port=DRONE if k % 2 == 0 else EVIL) for k in range(20)
    ]
    assert len(physics_hits(r, stream)) == 1  # cooldown: one alert per attacker per 10 s
    r = _rules()
    r.enabled["telemetry_physics"] = False
    assert physics_hits(r, stream) == []
