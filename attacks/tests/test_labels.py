"""Labels (FR-10): every attack phase writes a matched start/end pair, even on error or Ctrl-C."""

from __future__ import annotations

import pytest
from tests.conftest import read_labels

from attacks.labels import LabelWriter
from dronenet_common import AttackType


def _attacker() -> dict[str, object]:
    return {"ip": "127.0.0.1", "port": 14999, "sys_id": 42}


def test_phase_writes_start_then_end(redis) -> None:  # type: ignore[no-untyped-def]
    writer = LabelWriter(redis, "inj-001")
    with writer.phase(AttackType.COMMAND_INJECTION, 1, _attacker(), {"rate_hz": 5}):
        pass
    labels = read_labels(redis)
    assert [lbl.phase.value for lbl in labels] == ["start", "end"]
    assert all(str(lbl.run_id) == writer.run_id for lbl in labels)
    assert all(lbl.attack_type == AttackType.COMMAND_INJECTION for lbl in labels)
    assert labels[0].scenario_id == "inj-001"


def test_end_is_written_even_when_the_body_raises(redis) -> None:  # type: ignore[no-untyped-def]
    writer = LabelWriter(redis, "boom-1")
    with pytest.raises(RuntimeError), writer.phase(AttackType.REPLAY, 1, _attacker(), {}):
        raise RuntimeError("attack crashed mid-run")
    assert [lbl.phase.value for lbl in read_labels(redis)] == ["start", "end"]


def test_end_is_written_on_keyboard_interrupt(redis) -> None:  # type: ignore[no-untyped-def]
    writer = LabelWriter(redis, "ctrlc-1")
    with pytest.raises(KeyboardInterrupt), writer.phase(AttackType.FLOODING, 2, _attacker(), {}):
        raise KeyboardInterrupt
    labels = read_labels(redis)
    assert [lbl.phase.value for lbl in labels] == ["start", "end"]
    assert labels[1].target_sys_id == 2


def test_each_phase_shares_one_run_id(redis) -> None:  # type: ignore[no-untyped-def]
    writer = LabelWriter(redis, "multi-1")
    for attack in (AttackType.FLOODING, AttackType.REPLAY):
        with writer.phase(attack, 1, _attacker(), {}):
            pass
    labels = read_labels(redis)
    assert len(labels) == 4
    assert {str(lbl.run_id) for lbl in labels} == {writer.run_id}


def test_the_start_label_carries_when_the_attacks_signal_begins(redis) -> None:  # type: ignore[no-untyped-def]
    """ADR-0017: planned first malicious frame = start label time + offset; end labels omit it."""
    writer = LabelWriter(redis, "rep-1", clock=lambda: 1000.0)
    with writer.phase(AttackType.REPLAY, 1, _attacker(), {}, first_malicious_offset_s=0.5):
        pass
    start, end = read_labels(redis)
    assert start.first_malicious_ts == 1000.5
    assert end.first_malicious_ts is None


def test_without_an_offset_the_field_is_left_out(redis) -> None:  # type: ignore[no-untyped-def]
    writer = LabelWriter(redis, "inj-2")
    with writer.phase(AttackType.COMMAND_INJECTION, 1, _attacker(), {}):
        pass
    raw = [fields for _, fields in redis.xrange("mav:labels")]
    assert raw
    assert all(b"first_malicious_ts" not in f[b"data"] for f in raw)  # unchanged wire format
