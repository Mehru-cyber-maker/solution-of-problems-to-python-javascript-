"""Runner end-to-end: normal prelude + phase through fake SITL, guard refusal, kill switch, and the
prelude mode (live real-SITL wait vs. synthetic normal flight)."""

from __future__ import annotations

import socket
import threading
from collections.abc import Callable, Iterator

import pytest
from tests.conftest import free_udp_ports, read_labels

from attacks.config import AttackConfig, PreludeMode
from attacks.generators import DEFAULT_ROLE
from attacks.guard import TargetNotAllowedError
from attacks.runner import PreludePortsInUseError, ScenarioRunner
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


def _cfg(mode: PreludeMode = PreludeMode.AUTO) -> AttackConfig:
    """One drone on free ports, so no test depends on 14550/14580 being free on the machine."""
    listen, gcs_side, drone, gcs = free_udp_ports(4)
    return AttackConfig(
        drones=1,
        listen_base_port=listen,
        gcs_side_base_port=gcs_side,
        drone_base_port=drone,
        gcs_port=gcs,
        prelude_mode=mode,
    )


@pytest.fixture
def real_gcs() -> Iterator[Callable[[int], socket.socket]]:
    """Stand-in for QGroundControl / PX4: holds a port the way they do (wildcard bind)."""
    held: list[socket.socket] = []

    def hold(port: int) -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("0.0.0.0", port))  # noqa: S104 - mimics QGC/PX4, closed at teardown
        held.append(sock)
        return sock

    yield hold
    for sock in held:
        sock.close()


class RecordingUdpSender(UdpSender):
    """A real UdpSender that also records which source ports it bound."""

    def __init__(self, host: str = "127.0.0.1") -> None:
        super().__init__(host)
        self.bound: set[int] = set()

    def send(self, dest_port: int, src_port: int, data: bytes) -> None:
        self.bound.add(src_port)
        super().send(dest_port, src_port, data)


def test_prelude_then_attack_reaches_sitl_and_labels(redis, fast_clock, fake_sitl) -> None:  # type: ignore[no-untyped-def]
    cfg = _cfg()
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
    assert stats.prelude_mode == "synthetic"  # nothing holds the legitimate ports
    assert stats.normal_packets > 0
    assert stats.attack_packets["command_injection"] > 0
    assert sitl.drain(), "the injected commands did not reach the fake SITL"
    labels = read_labels(redis)
    assert [lbl.phase.value for lbl in labels] == ["start", "end"]
    # an injection is malicious from its first frame, which is played at the start label's time
    assert labels[0].first_malicious_ts is not None
    assert labels[0].ts <= labels[0].first_malicious_ts < labels[1].ts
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


def test_auto_prelude_waits_when_real_sitl_holds_the_ports(  # type: ignore[no-untyped-def]
    redis, fast_clock, fake_sitl, real_gcs
) -> None:
    """Phase 3b known issue: with real PX4/QGC running, the prelude must not bind their ports."""
    cfg = _cfg()
    gcs = real_gcs(cfg.gcs_port)
    gcs.settimeout(0.2)
    scenario = _scenario(normal_s=3.0)
    sitl = fake_sitl(cfg.dest_port(DEFAULT_ROLE[AttackType.COMMAND_INJECTION], 1))
    sender = RecordingUdpSender(cfg.host)
    runner = ScenarioRunner(cfg, redis, sender, sleeper=fast_clock.sleep, clock=fast_clock.now)
    try:
        stats = runner.run(scenario)
    finally:
        sender.close()
    assert stats.prelude_mode == "live"
    assert stats.normal_packets == 0
    assert not sender.bound & set(cfg.legitimate_ports()), "bound a real endpoint's port"
    assert sender.bound == {scenario.phases[0].attacker.port}
    assert fast_clock.t >= 3.0, "the live prelude did not wait normal_prelude_s"
    assert sitl.drain(), "the attack phase still has to run after the live prelude"
    assert [lbl.phase.value for lbl in read_labels(redis)] == ["start", "end"]
    with pytest.raises(TimeoutError):
        gcs.recvfrom(65535)  # the simulator never talked to the real GCS port


def test_forced_synthetic_prelude_refuses_held_ports_before_sending(  # type: ignore[no-untyped-def]
    redis, real_gcs
) -> None:
    cfg = _cfg(PreludeMode.SYNTHETIC)
    real_gcs(cfg.drone_base_port)
    sender = RecordingUdpSender(cfg.host)
    runner = ScenarioRunner(cfg, redis, sender)
    with pytest.raises(PreludePortsInUseError, match=str(cfg.drone_base_port)):
        runner.run(_scenario(normal_s=2.0))
    sender.close()
    assert sender.bound == set()
    assert read_labels(redis) == []


def test_forced_live_prelude_sends_nothing_even_without_real_sitl(  # type: ignore[no-untyped-def]
    redis, fast_clock, fake_sitl
) -> None:
    cfg = _cfg(PreludeMode.LIVE)
    fake_sitl(cfg.dest_port(DEFAULT_ROLE[AttackType.COMMAND_INJECTION], 1))
    sender = RecordingUdpSender(cfg.host)
    runner = ScenarioRunner(cfg, redis, sender, sleeper=fast_clock.sleep, clock=fast_clock.now)
    stats = runner.run(_scenario(normal_s=2.0))
    sender.close()
    assert (stats.prelude_mode, stats.normal_packets) == ("live", 0)
    assert stats.attack_packets["command_injection"] > 0


def test_kill_switch_during_the_live_prelude_stops_without_labels(  # type: ignore[no-untyped-def]
    redis, fast_clock
) -> None:
    cfg = _cfg(PreludeMode.LIVE)
    stop = threading.Event()
    waits: list[float] = []

    def sleeper(seconds: float) -> None:
        waits.append(seconds)
        fast_clock.sleep(seconds)
        if len(waits) == 2:
            stop.set()  # Ctrl-C half a second into a 60 s prelude

    sender = RecordingUdpSender(cfg.host)
    runner = ScenarioRunner(cfg, redis, sender, stop=stop, sleeper=sleeper, clock=fast_clock.now)
    stats = runner.run(_scenario(normal_s=60.0))
    sender.close()
    assert stats.stopped_early is True
    assert len(waits) == 2
    assert max(waits) <= 0.25  # responsive, not one 60 s sleep
    assert sender.bound == set()
    assert read_labels(redis) == []  # no phase started, so no start/end pair


def test_no_prelude_does_not_probe_or_report_a_mode(redis, fast_clock, fake_sitl) -> None:  # type: ignore[no-untyped-def]
    cfg = _cfg(PreludeMode.SYNTHETIC)
    fake_sitl(cfg.dest_port(DEFAULT_ROLE[AttackType.COMMAND_INJECTION], 1))
    runner = ScenarioRunner(
        cfg, redis, UdpSender(cfg.host), sleeper=fast_clock.sleep, clock=fast_clock.now
    )
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as held:
        held.bind((cfg.host, cfg.gcs_port))  # would make a forced synthetic prelude refuse
        stats = runner.run(_scenario(normal_s=0.0))
    runner.sender.close()
    assert stats.prelude_mode == ""
    assert stats.attack_packets["command_injection"] > 0
