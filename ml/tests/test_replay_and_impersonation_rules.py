"""Phase 9-2 fast-path fixes: rule (d) ``replayed_command`` and HEARTBEAT impersonation typing.

Review findings D-1 (a spoofer's fresh HEARTBEATs were typed ``replay``) and D-2 (no rule typed a
replayed command until the classifier's window filled). ADR-0017.
"""

from __future__ import annotations

import pytest
from tests.conftest import MINI_CFG, msg

from dronenet_common import AttackType
from ml.rules import RULE_NAMES, FastPathRules

GCS_PORT = 14550
EVIL = 14999
CMD = "fd21000000ffbe4c00" + "00" * 30  # one captured COMMAND_LONG frame (bytes are opaque here)


def _rules() -> FastPathRules:
    return FastPathRules(MINI_CFG.known_sys_ids, MINI_CFG.known_endpoints, MINI_CFG.drone_sys_ids)


def _cmd(ts: float, port: int, raw_hex: str = CMD):  # type: ignore[no-untyped-def]
    """A COMMAND_LONG under the GCS's sys_id/comp_id, from ``port``."""
    return msg(ts, sys_id=255, comp_id=190, port=port, msg_type="COMMAND_LONG", raw_hex=raw_hex)


def test_the_first_repeat_of_a_captured_command_is_typed_replay() -> None:
    r = _rules()
    original = _cmd(10.0, GCS_PORT)  # the real GCS sends it once
    assert r.check(original) == []
    hits = r.check(_cmd(10.4, EVIL))  # the attacker sends the same bytes
    assert [h.rule for h in hits] == ["replayed_command"]
    hit = hits[0]
    assert hit.attack_type == AttackType.REPLAY
    assert hit.endpoint == ("127.0.0.1", EVIL)
    assert hit.ts == 10.4  # at the first repeat: no window to fill
    assert hit.evidence[0] is original  # what was captured, cited first
    assert hit.evidence[-1].src_port == EVIL
    assert hit.model_version == "rule-replayed_command"


def test_a_self_captured_sequence_is_typed_replay_at_its_first_repeat() -> None:
    """The simulator's replay: N fresh frames from the attacker, then the same N again."""
    r = _rules()
    frames = [CMD[:-2] + f"{i:02x}" for i in range(5)]
    hits = []
    for i in range(10):
        hits += [(i, h) for h in r.check(_cmd(1.0 + 0.1 * i, EVIL, raw_hex=frames[i % 5]))]
    assert [(i, h.rule) for i, h in hits] == [(5, "replayed_command")]  # then the cooldown holds


def test_repeats_from_known_endpoints_and_new_commands_do_not_fire() -> None:
    r = _rules()
    assert r.check(_cmd(1.0, GCS_PORT)) == []
    assert r.check(_cmd(1.5, GCS_PORT)) == []  # the GCS itself: never a replay suspect
    assert r.check(_cmd(2.0, EVIL, raw_hex=CMD[:-2] + "ff")) == []  # different bytes


def test_a_repeated_heartbeat_is_not_a_replayed_command() -> None:
    r = _rules()
    hb = "fd0900000aff" + "00" * 15
    r.check(msg(1.0, sys_id=255, comp_id=190, port=GCS_PORT, raw_hex=hb))
    assert r.check(msg(1.2, sys_id=42, port=EVIL, raw_hex=hb)) == []


def test_a_command_older_than_the_frame_memory_is_forgotten() -> None:
    r = _rules()
    r.check(_cmd(1.0, GCS_PORT))
    assert r.check(_cmd(1.0 + r.frame_memory_s + 1, EVIL)) == []


def test_the_rule_can_be_switched_off() -> None:
    r = _rules()
    assert "replayed_command" in RULE_NAMES
    r.enabled["replayed_command"] = False
    r.check(_cmd(1.0, GCS_PORT))
    assert r.check(_cmd(1.1, EVIL)) == []


def test_heartbeat_impersonation_of_the_gcs_is_spoofed_sysid_even_when_bytes_collide() -> None:
    """D-1: the GCS heartbeat payload is constant, so a spoofer's fresh HEARTBEAT is byte-identical
    to an old legitimate one whenever the two sequence numbers coincide. That is not a replay."""
    r = _rules()
    hits = []
    for k in range(6):
        t = 1.0 + k * 0.3
        same = f"fd09000000{k:02x}ffbe" + "00" * 9  # identical bytes from both senders
        hits += r.check(msg(t, sys_id=255, comp_id=190, port=GCS_PORT, raw_hex=same))
        hits += r.check(msg(t + 0.1, sys_id=255, comp_id=190, port=EVIL, raw_hex=same))
    assert [h.rule for h in hits] == ["sysid_two_endpoints"]
    assert hits[0].attack_type == AttackType.SPOOFED_SYSID


def test_heartbeat_impersonation_of_a_drone_is_spoofed_sysid() -> None:
    r = _rules()
    hits = []
    for k in range(6):
        t = 1.0 + k * 0.3
        hits += r.check(msg(t, sys_id=1, port=14580))
        hits += r.check(msg(t + 0.1, sys_id=1, port=EVIL))
    assert hits
    assert hits[0].attack_type == AttackType.SPOOFED_SYSID


def test_gps_injection_repeating_an_old_run_is_gps_tampering_not_replay() -> None:
    """Phase 9-2 e2e: the simulator's GPS frames are deterministic, so a later run with the same
    parameters sends bytes seen minutes earlier. Only a frame seen within the frame memory makes a
    replay, as in ``_is_repeat``; an older sighting is forgotten and recorded afresh."""
    r = _rules()

    def gps(t: float, port: int, k: int):  # type: ignore[no-untyped-def]
        return msg(t, sys_id=1, port=port, msg_type="GLOBAL_POSITION_INT", raw_hex=f"fd1c{k:04x}")

    def inject(t0: float) -> list:  # type: ignore[type-arg]
        hits = []
        for k in range(6):
            t = t0 + k * 0.2
            hits += r.check(gps(t, 14580, 1000 + int(t * 10)))  # the drone's own fixes
            hits += r.check(gps(t + 0.1, EVIL, k))  # the attacker's, same bytes every run
        return [h for h in hits if h.rule == "sysid_two_endpoints"]

    first = inject(10.0)
    assert first[0].attack_type == AttackType.GPS_TAMPERING
    t_again = 10.0 + r.frame_memory_s + 100  # the next run with the same parameters
    again = inject(t_again)
    assert again[0].attack_type == AttackType.GPS_TAMPERING
    # The old sighting was replaced by this run's, so the same bytes soon after are a repeat.
    assert r._is_repeat(gps(t_again + 5, EVIL, 0))


def test_offline_rule_d_latency_is_also_measured_from_the_first_repeated_frame() -> None:
    """ADR-0017: the evaluation reports rule (d) from the label start and from the first repeat."""
    from ml.dataset import Interval
    from ml.evaluate import fast_path_eval, replay_signal_starts

    iv = Interval(
        run_id="r1",
        scenario_id="ds-replay-0-1",
        attack_type="replay",
        target=1,
        attacker=("127.0.0.1", EVIL),
        attacker_sys_id=255,
        start=10.0,
        end=14.0,
        seed=1,
        param_set=0,
    )
    frames = ["fd01" + f"{k:02x}" * 4 for k in range(3)]
    sent = [(10.1, frames[0]), (10.2, frames[1]), (10.3, frames[2]), (10.9, frames[0])]
    msgs = [
        msg(t, sys_id=255, comp_id=190, port=EVIL, msg_type="COMMAND_LONG", raw_hex=h)
        for t, h in sent
    ]
    starts = replay_signal_starts(msgs, [iv])
    assert starts == {"r1": 10.9}
    r = _rules()
    hits = [h for m in msgs for h in r.check(m)]
    out = fast_path_eval(hits, [iv], [], starts)
    rule_d = out["per_rule"]["replayed_command"]
    assert rule_d["p95_ms"] == pytest.approx(900, abs=2)  # from the label start
    assert out["replayed_command_from_signal"]["p95_ms"] == pytest.approx(0, abs=2)
