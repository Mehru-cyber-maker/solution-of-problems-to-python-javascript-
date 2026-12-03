"""Runner end-to-end: normal prelude + phase through fake SITL, guard refusal, kill switch."""

from __future__ import annotations

import threading

import pytest
from tests.conftest import free_udp_ports, read_labels

from attacks.config import AttackConfig
from attacks.generators import DEFAULT_ROLE
from attacks.guard import TargetNotAllowedError
from attacks.runner import ScenarioRunner
from attacks.scenarios import AttackerSpec, PhaseSpec, Scenario
from attacks.sender import DryRunSender, UdpSender
from dronenet_common import AttackType


def _scenario(normal_s: float = 2.0, **phase_kw: object) -> Scenario:
    base = {
        "attack_type": AttackType.COMMAND_INJECTION,
        "duration_s": 2.0,
        "target_sys_id": 1,
        "attacker": AttackerSpec(sys_id=42, port=free_udp_ports(1)[0]),
    }
    base.update(phase_kw)
    return Scenario(
        scenario_id="run-1",
        seed=1,
        normal_prelude_s=normal_s,
        phases=[PhaseSpec(**base)],  # type: ignore[arg-type]
    )


def test_prelude_then_attack_reaches_sitl_and_labels(redis, fast_clock, fake_sitl) -> None:  # type: ignore[no-untyped-def]
    listen, gcs_side = free_udp_ports(2)
    cfg = AttackConfig(drones=1, listen_base_port=listen, gcs_side_base_port=gcs_side)
    scenario = _scenario()
    dest = cfg.dest_port(DEFAULT_ROLE[AttackType.COMMAND_INJECTION], 1)
    sitl = fake_sitl(dest)
    runner = ScenarioRunner(
        cfg, redis, UdpSender(cfg.host), sleeper=fast_clock.sleep, clock=fast_clock.now
    )
    try:
        stats = runner.run(scenario)
    finally:
        runner.sender.close()
    assert stats.normal_packets > 0
    assert stats.attack_packets["command_injection"] > 0
    assert sitl.drain(), "the injected commands did not reach the fake SITL"
    assert [lbl.phase.value for lbl in read_labels(redis)] == ["start", "end"]
    assert stats.stopped_early is False


def test_non_local_target_is_refused_before_sending(redis) -> None:  # type: ignore[no-untyped-def]
    cfg = AttackConfig(host="8.8.8.8")
    runner = ScenarioRunner(cfg, redis, DryRunSender(), dry_run=False)
    with pytest.raises(TargetNotAllowedError):
        runner.run(_scenario(normal_s=0.0))
    assert read_labels(redis) == []


def test_kill_switch_stops_but_still_writes_end_labels(redis, fake_sitl) -> None:  # type: ignore[no-untyped-def]
    listen, gcs_side = free_udp_ports(2)
    cfg = AttackConfig(drones=1, listen_base_port=listen, gcs_side_base_port=gcs_side)
    stop = threading.Event()
    fake_sitl(cfg.dest_port(DEFAULT_ROLE[AttackType.FLOODING], 1))

    def sleeper(_seconds: float) -> None:
        stop.set()  # the operator hits Ctrl-C after the first scheduled wait

    runner = ScenarioRunner(
        cfg, redis, UdpSender(cfg.host), stop=stop, sleeper=sleeper, clock=lambda: 0.0
    )
    stats = runner.run(
        _scenario(normal_s=0.0, attack_type=AttackType.FLOODING, duration_s=5.0, rate_hz=50.0)
    )
    runner.sender.close()
    assert stats.stopped_early is True
    # the end label is still written for the interrupted phase
    assert [lbl.phase.value for lbl in read_labels(redis)] == ["start", "end"]


def test_dry_run_sends_nothing_and_writes_no_labels(redis, capsys) -> None:  # type: ignore[no-untyped-def]
    cfg = AttackConfig(drones=1)
    runner = ScenarioRunner(cfg, None, DryRunSender(), dry_run=True)
    stats = runner.run(_scenario(normal_s=1.0))
    assert stats.attack_packets["command_injection"] > 0
    assert read_labels(redis) == []  # nothing written to Redis
    assert "[dry-run]" in capsys.readouterr().out


def test_live_run_without_redis_is_rejected() -> None:
    runner = ScenarioRunner(AttackConfig(drones=1), None, UdpSender(), dry_run=False)
    with pytest.raises(ValueError, match="needs a Redis client"):
        runner.run(_scenario(normal_s=0.0))
    runner.sender.close()
