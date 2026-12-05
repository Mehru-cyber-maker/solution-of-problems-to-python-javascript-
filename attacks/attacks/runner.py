"""Scenario runner: normal prelude → attack phases, with the caps, kill switch and labels wired in.

The runner never decides *what* to send (the generators do); it enforces timing, the Ctrl-C kill
switch and start/end labels, and maps each planned packet to a (dest port, source port) through the
config's port map. The target host is checked by the localhost guard once, before anything is sent.
``dry_run`` prints the plan and sends nothing (and writes no labels).

The normal prelude depends on what is running (``PreludeMode``): against real PX4 SITL and a GCS the
runner only waits, because their traffic is the normal flight and their ports (``14580+i``,
``14550``) are taken; without them it generates synthetic normal flight from those ports.
"""

from __future__ import annotations

import logging
import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from attacks import guard
from attacks.config import AttackConfig, PreludeMode
from attacks.generators import EffectivePhase, first_malicious_offset, generate, resolve_phase
from attacks.labels import LabelWriter
from attacks.normal import normal_flight
from attacks.scenarios import Scenario
from attacks.sender import DryRunSender, Sender, ports_in_use
from dronenet_common import AttackType

log = logging.getLogger("attacks.runner")

WAIT_STEP_S = 0.25  # longest uninterruptible sleep while waiting (Ctrl-C reaction time)


class PreludePortsInUseError(RuntimeError):
    """A synthetic prelude was forced while real endpoints hold the ports it would send from."""


@dataclass(frozen=True)
class Send:
    offset_s: float
    dest_port: int
    src_port: int
    data: bytes
    note: str


@dataclass
class RunStats:
    run_id: str = ""
    scenario_id: str = ""
    prelude_mode: str = ""
    normal_packets: int = 0
    attack_packets: dict[str, int] = field(default_factory=dict)
    bytes_sent: int = 0
    stopped_early: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "scenario_id": self.scenario_id,
            "prelude_mode": self.prelude_mode,
            "normal_packets": self.normal_packets,
            "attack_packets": self.attack_packets,
            "total_packets": self.normal_packets + sum(self.attack_packets.values()),
            "bytes_sent": self.bytes_sent,
            "stopped_early": self.stopped_early,
        }


class ScenarioRunner:
    def __init__(
        self,
        cfg: AttackConfig,
        redis: Any | None,
        sender: Sender,
        *,
        stop: threading.Event | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        dry_run: bool = False,
    ) -> None:
        self.cfg = cfg
        self.redis = redis
        self.sender = sender
        self.stop = stop or threading.Event()
        self.sleeper = sleeper
        self.clock = clock
        self.dry_run = dry_run or isinstance(sender, DryRunSender)

    def run(self, scenario: Scenario) -> RunStats:
        attacker_ip = guard.pinned_address(self.cfg.host, extra_cidrs=self.cfg.extra_allowed_cidr)
        sender_host = getattr(self.sender, "host", attacker_ip)
        if sender_host != attacker_ip:  # the sender was pinned to another address than the config
            raise guard.TargetNotAllowedError(
                f"sender targets {sender_host}, but the configured host resolves to {attacker_ip}"
            )
        stats = RunStats(scenario_id=scenario.scenario_id)
        mode = self.resolve_prelude_mode() if scenario.normal_prelude_s > 0 else None
        stats.prelude_mode = mode.value if mode else ""
        writer: LabelWriter | None = None
        if not self.dry_run:
            if self.redis is None:
                raise ValueError(
                    "a live run needs a Redis client for labels; pass one or use dry_run"
                )
            writer = LabelWriter(self.redis, scenario.scenario_id)
            stats.run_id = writer.run_id

        if mode is PreludeMode.LIVE:
            self._wait_live(scenario.normal_prelude_s)
        elif mode is PreludeMode.SYNTHETIC:
            self._play_normal(scenario, stats)

        for index, phase in enumerate(scenario.phases):
            if self.stop.is_set():
                break
            eff = resolve_phase(phase, self.cfg, attacker_ip)
            rng = random.Random(  # noqa: S311 - reproducible test data, not crypto
                f"{scenario.seed}:{index}:{eff.attack_type.value}"
            )
            sends = self._attack_sends(eff, rng)
            if writer is None:  # dry run
                self._preview(eff, sends)
                self._count(stats, eff.attack_type, sends)
                continue
            with writer.phase(
                eff.attack_type,
                eff.target_sys_id,
                eff.label_attacker(),
                eff.label_params(),
                first_malicious_offset_s=first_malicious_offset(
                    eff.attack_type, [(s.offset_s, s.data) for s in sends]
                ),
            ):
                self._play(sends)
            self._count(stats, eff.attack_type, sends)
        stats.stopped_early = self.stop.is_set()
        return stats

    def resolve_prelude_mode(self) -> PreludeMode:
        """Pick live or synthetic for the prelude; refuse a synthetic one that would collide."""
        held = ports_in_use(self.cfg.host, self.cfg.legitimate_ports())
        mode = self.cfg.prelude_mode
        if mode is PreludeMode.AUTO:
            mode = PreludeMode.LIVE if held else PreludeMode.SYNTHETIC
            log.info(
                "normal prelude: %s (%s)",
                mode.value,
                f"ports {held} are held by real endpoints" if held else "no real endpoints found",
            )
        elif mode is PreludeMode.SYNTHETIC and held:
            raise PreludePortsInUseError(
                f"synthetic normal flight sends from ports {held}, which another process (real "
                "PX4 SITL or a GCS?) already holds on "
                f"{self.cfg.host}; use --prelude live (or auto) when real SITL is running"
            )
        return mode

    def _wait_live(self, seconds: float) -> None:
        """Let real SITL traffic be the prelude: send nothing, stay responsive to Ctrl-C."""
        if self.dry_run:
            print(f"[dry-run] normal prelude: live, wait {seconds:.0f}s for real SITL traffic")
            return
        deadline = self.clock() + seconds
        while not self.stop.is_set():
            left = deadline - self.clock()
            if left <= 0:
                return
            self.sleeper(min(left, WAIT_STEP_S))

    def _attack_sends(self, eff: EffectivePhase, rng: random.Random) -> list[Send]:
        sends = [
            Send(
                pk.offset_s,
                self.cfg.dest_port(pk.role, eff.target_sys_id),
                eff.attacker_port,
                pk.data,
                pk.note,
            )
            for pk in generate(eff, rng)
        ]
        sends.sort(key=lambda s: s.offset_s)
        return sends

    def _play_normal(self, scenario: Scenario, stats: RunStats) -> None:
        rng = random.Random(f"{scenario.seed}:normal")  # noqa: S311 — reproducible
        sends = [
            Send(
                s.offset_s,
                self.cfg.dest_port(s.role, s.target_sys_id),
                self.cfg.legitimate_src_port(s.role, s.target_sys_id),
                s.data,
                s.note,
            )
            for s in normal_flight(self.cfg, scenario.normal_prelude_s, rng)
        ]
        sends.sort(key=lambda s: s.offset_s)
        if self.dry_run:
            print(
                f"[dry-run] normal prelude: synthetic, {len(sends)} packets "
                f"over {scenario.normal_prelude_s:.0f}s"
            )
        else:
            self._play(sends)
        stats.normal_packets += len(sends)
        stats.bytes_sent += sum(len(s.data) for s in sends)

    def _play(self, sends: list[Send]) -> None:
        start = self.clock()
        for send in sends:
            if self.stop.is_set():
                return
            wait = (start + send.offset_s) - self.clock()
            if wait > 0:
                self.sleeper(wait)
            self.sender.send(send.dest_port, send.src_port, send.data)

    def _preview(self, eff: EffectivePhase, sends: list[Send]) -> None:
        print(
            f"[dry-run] {eff.attack_type.value}: {len(sends)} packets, role={eff.role.value}, "
            f"rate={eff.rate_hz:g} Hz, {eff.duration_s:g}s, target sys {eff.target_sys_id} "
            f"via port {sends[0].dest_port if sends else '-'} "
            f"from {eff.attacker_ip}:{eff.attacker_port}"
        )
        for send in sends[:3]:
            print(f"    +{send.offset_s:6.3f}s  {send.note}")
        if len(sends) > 3:
            print(f"    … {len(sends) - 3} more")

    @staticmethod
    def _count(stats: RunStats, attack_type: AttackType, sends: list[Send]) -> None:
        stats.attack_packets[attack_type.value] = stats.attack_packets.get(
            attack_type.value, 0
        ) + len(sends)
        stats.bytes_sent += sum(len(s.data) for s in sends)


def install_kill_switch(runner: ScenarioRunner) -> None:
    """Make Ctrl-C / SIGTERM stop the run cleanly (labels still get their end, FR-10, FR-12)."""
    import signal

    def handler(_signum: int, _frame: Any) -> None:
        log.warning("stop requested: finishing the current phase and writing end labels")
        runner.stop.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, handler)
