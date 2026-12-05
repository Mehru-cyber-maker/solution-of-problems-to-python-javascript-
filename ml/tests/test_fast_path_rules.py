"""FR-24: fast-path rules alert per message, before the ML window fills."""

from __future__ import annotations

from tests.conftest import MINI_CFG, msg

from dronenet_common import AttackType
from ml.dataset import Dataset, pair_labels
from ml.rules import FastPathRules

GCS = ("127.0.0.1", 14550)
EVIL = 14999


def _rules() -> FastPathRules:
    return FastPathRules(MINI_CFG.known_sys_ids, MINI_CFG.known_endpoints, MINI_CFG.drone_sys_ids)


def test_unknown_sysid_command_fires_on_the_first_message() -> None:
    r = _rules()
    m = msg(10.0, sys_id=42, port=EVIL, msg_type="COMMAND_LONG", payload={"command": 400})
    hits = r.check(m)
    assert len(hits) == 1
    hit = hits[0]
    assert hit.rule == "unknown_sysid_command"
    assert hit.attack_type == AttackType.COMMAND_INJECTION
    assert hit.endpoint == ("127.0.0.1", EVIL)
    assert hit.ts == 10.0  # zero added latency
    assert m in hit.evidence
    assert hit.model_version == "rule-unknown_sysid_command"


def test_command_type_decides_the_first_guess() -> None:
    r = _rules()
    p = r.check(msg(1.0, sys_id=42, port=EVIL, msg_type="PARAM_SET"))
    m = r.check(msg(1.0, sys_id=43, port=EVIL + 1, msg_type="MISSION_COUNT"))
    assert p[0].attack_type == AttackType.PARAM_TAMPERING
    assert m[0].attack_type == AttackType.MISSION_TAMPERING


def test_known_senders_and_unknown_non_commands_do_not_fire() -> None:
    r = _rules()
    assert r.check(msg(1.0, sys_id=255, comp_id=190, port=14550, msg_type="COMMAND_LONG")) == []
    assert r.check(msg(1.1, sys_id=254, port=45000, msg_type="HEARTBEAT")) == []  # monitor
    assert r.check(msg(1.2, sys_id=254, port=45000, msg_type="PARAM_REQUEST_READ")) == []


def test_interleaved_endpoints_for_one_sysid_fire_with_the_intruder() -> None:
    r = _rules()
    hits = []
    for k in range(4):
        t = 10.0 + k * 0.2
        hits += r.check(msg(t, sys_id=255, comp_id=190, port=14550))
        hits += r.check(msg(t + 0.1, sys_id=255, comp_id=190, port=EVIL))
    assert len(hits) == 1  # then the cooldown holds
    assert hits[0].rule == "sysid_two_endpoints"
    assert hits[0].attack_type == AttackType.SPOOFED_SYSID
    assert hits[0].endpoint == ("127.0.0.1", EVIL)
    assert all(e.src_port == EVIL for e in hits[0].evidence)


def test_a_single_endpoint_change_is_not_impersonation() -> None:
    r = _rules()
    hits = []
    for k in range(10):
        hits += r.check(msg(1.0 + k * 0.1, sys_id=255, comp_id=190, port=14550))
    for k in range(10):
        hits += r.check(msg(2.0 + k * 0.1, sys_id=255, comp_id=190, port=50000))
    assert hits == []


def test_impersonating_a_drone_is_typed_by_what_the_intruder_sends() -> None:
    gps, tel, rep = _rules(), _rules(), _rules()
    out = {"gps": [], "tel": [], "rep": []}
    for k in range(6):
        t = 5.0 + k * 0.15
        for name, r in (("gps", gps), ("tel", tel), ("rep", rep)):
            out[name] += r.check(msg(t, sys_id=1, port=14580, msg_type="ATTITUDE"))
        out["gps"] += gps.check(msg(t + 0.05, sys_id=1, port=EVIL, msg_type="GLOBAL_POSITION_INT"))
        out["tel"] += tel.check(msg(t + 0.05, sys_id=1, port=EVIL, msg_type="BATTERY_STATUS"))
        frame = "fd1c" + "00" * 20 + f"{k:02x}"  # the intruder sends each frame twice
        for dt in (0.05, 0.07):  # (a repeated HEARTBEAT would not count: constant payload)
            out["rep"] += rep.check(
                msg(t + dt, sys_id=1, port=EVIL, msg_type="ATTITUDE", raw_hex=frame)
            )
    assert out["gps"][0].attack_type == AttackType.GPS_TAMPERING
    assert out["tel"][0].attack_type == AttackType.TELEMETRY_TAMPERING
    assert out["rep"][0].attack_type == AttackType.REPLAY


def test_cooldown_expires() -> None:
    r = _rules()
    first = r.check(msg(1.0, sys_id=42, port=EVIL, msg_type="COMMAND_LONG"))
    again = r.check(msg(5.0, sys_id=42, port=EVIL, msg_type="COMMAND_LONG"))
    later = r.check(msg(11.5, sys_id=42, port=EVIL, msg_type="COMMAND_LONG"))
    assert (len(first), len(again), len(later)) == (1, 0, 1)


def test_on_the_mini_fixture_rules_never_fire_on_normal_sessions(  # type: ignore[no-untyped-def]
    mini_messages, mini_labels, mini_dataset: Dataset
) -> None:
    r = _rules()
    hits = [h for m in mini_messages for h in r.check(m)]
    intervals = pair_labels(mini_labels)

    def matches(h) -> bool:  # type: ignore[no-untyped-def]
        return any(
            iv.target == h.drone_id
            and iv.attacker == h.endpoint
            and iv.start - 0.5 <= h.ts <= iv.end + 0.5
            for iv in intervals
        )

    assert hits
    assert all(matches(h) for h in hits)  # no false alarm, incl. hard negatives
    detected = {
        iv.attack_type for iv in intervals for h in hits if matches(h) and h.endpoint == iv.attacker
    }
    assert {"command_injection", "param_tampering", "mission_tampering"} <= detected
