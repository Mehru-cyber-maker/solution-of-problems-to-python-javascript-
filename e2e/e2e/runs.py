"""Attack runs: the Phase 3b simulator's scenarios, one new attacker endpoint per run.

Runs are interleaved by type (run 0 of every type, then run 1, ...), so a slow drift in the stack
(a growing table, a warming cache) affects every type alike. Run ``i`` of a type uses parameter
set ``i % 3`` from ``attacks.dataset.PARAM_SETS``, seed ``cfg.seed + i``, target drone
``1 + i % drones`` and its own attacker UDP port. The attacker sys_id is ``40 + param set``, as in
the dataset. Nothing here sends a packet itself: the simulator's ``ScenarioRunner`` does, with its
localhost guard, rate cap, duration cap and ``end`` label in a ``finally``.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import asdict, dataclass
from typing import Any

import redis

from attacks.dataset import PARAM_SETS
from attacks.runner import ScenarioRunner
from attacks.scenarios import Scenario
from attacks.sender import UdpSender
from dronenet_common import AttackType
from e2e.config import E2eConfig
from e2e.traffic import attack_config

log = logging.getLogger("e2e.runs")

ATTACKER_SYS_BASE = 40


@dataclass(frozen=True)
class PlannedRun:
    index: int  # global, in execution order
    attack_type: str
    repeat: int  # i-th run of this type
    param_set: int
    seed: int
    target_sys_id: int
    attacker_port: int
    attacker_sys_id: int
    rate_hz: float | None = None  # overrides the parameter set's rate (load phase)

    @property
    def scenario_id(self) -> str:
        return f"e2e-{self.attack_type.replace('_', '-')}-{self.repeat:03d}"

    def scenario(self, attack_s: float) -> Scenario:
        preset = PARAM_SETS[AttackType(self.attack_type)][self.param_set]
        phase: dict[str, Any] = {
            "attack_type": self.attack_type,
            "duration_s": attack_s,
            "target_sys_id": self.target_sys_id,
            "attacker": {"sys_id": self.attacker_sys_id, "port": self.attacker_port},
            "params": preset.get("params", {}),
        }
        for key in ("rate_hz", "role"):
            if key in preset:
                phase[key] = preset[key]
        if self.rate_hz is not None:
            phase["rate_hz"] = self.rate_hz
        return Scenario.model_validate(
            {
                "scenario_id": self.scenario_id,
                "description": f"e2e: {self.attack_type} param-set {self.param_set}",
                "seed": self.seed,
                "normal_prelude_s": 0.0,  # the harness's own legitimate traffic runs throughout
                "phases": [phase],
            }
        )


def plan_runs(cfg: E2eConfig, *, port_offset: int = 0) -> list[PlannedRun]:
    out: list[PlannedRun] = []
    drones = cfg.topology.drones
    for repeat in range(cfg.runs_per_type):
        for attack_type in cfg.attack_types:
            p = repeat % len(PARAM_SETS[AttackType(attack_type)])
            index = len(out)
            out.append(
                PlannedRun(
                    index=index,
                    attack_type=attack_type,
                    repeat=repeat,
                    param_set=p,
                    seed=cfg.seed + repeat,
                    target_sys_id=1 + repeat % drones,
                    attacker_port=cfg.first_attacker_port + port_offset + index,
                    attacker_sys_id=ATTACKER_SYS_BASE + p,
                )
            )
    return out


@dataclass
class RunRecord:
    planned: PlannedRun
    run_id: str = ""
    wall_start: float = 0.0
    wall_end: float = 0.0
    packets: int = 0
    error: str = ""
    # filled from mav:labels after the run
    label_start: float | None = None
    label_end: float | None = None
    label_first_malicious: float | None = None  # ADR-0017

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


class AttackDriver:
    """Runs planned scenarios one at a time through the real simulator code."""

    def __init__(self, cfg: E2eConfig, redis_url: str, *, max_rate_hz: float = 200.0) -> None:
        self.cfg = cfg
        self.acfg = attack_config(cfg.topology, redis_url, max_rate_hz=max_rate_hz)
        self.redis = redis.Redis.from_url(redis_url)
        self.stop = threading.Event()

    def close(self) -> None:
        self.redis.close()

    def execute(self, run: PlannedRun, *, attack_s: float | None = None) -> RunRecord:
        rec = RunRecord(run)
        sender = UdpSender(self.acfg.host)
        runner = ScenarioRunner(self.acfg, self.redis, sender, stop=self.stop)
        rec.wall_start = time.time()
        try:
            stats = runner.run(run.scenario(attack_s or self.cfg.attack_s))
            rec.run_id = stats.run_id
            rec.packets = sum(stats.attack_packets.values())
        except Exception as exc:  # recorded and reported; the next run still goes ahead
            rec.error = f"{type(exc).__name__}: {exc}"
            log.exception("run %s failed", run.scenario_id)
        finally:
            sender.close()
            rec.wall_end = time.time()
        return rec

    def probe(self, run: PlannedRun, *, seconds: float = 2.0) -> RunRecord:
        """Re-send the same attack from the same endpoint (after its block was approved)."""
        return self.execute(run, attack_s=seconds)
