"""End-to-end run configuration (``make e2e``, ``make e2e-quick``; ``.env.example`` "End-to-end").

The topology mirrors compose: three drones on the sensor's default UDP ports, the GCS on 14550.
Every value can be overridden from the environment so the same run works against the local
process stack (this repo's CI and a cloud container) and against ``docker compose`` (the
developer machine with PX4 SITL).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# The eight MAVLink-level attack types simulated in SITL (CLAUDE.md "Attack -> detection signals").
ATTACK_TYPES: tuple[str, ...] = (
    "command_injection",
    "replay",
    "flooding",
    "spoofed_sysid",
    "gps_tampering",
    "param_tampering",
    "mission_tampering",
    "telemetry_tampering",
)


class Target(StrEnum):
    LOCAL = "local"  # every service as a local OS process (no Docker needed)
    COMPOSE = "compose"  # docker compose (developer machine)


@dataclass(frozen=True)
class Topology:
    """The legitimate system, exactly as compose describes it (SENSOR_* variables)."""

    host: str = "127.0.0.1"
    drones: int = 3
    listen_base_port: int = 14540  # proxy drone side
    gcs_side_base_port: int = 14560  # proxy GCS side
    drone_base_port: int = 14580  # each drone's own port
    gcs_port: int = 14550
    gcs_sys_id: int = 255

    def env(self) -> dict[str, str]:
        return {
            "SENSOR_DRONES": str(self.drones),
            "SENSOR_LISTEN_HOST": self.host,
            "SENSOR_LISTEN_BASE_PORT": str(self.listen_base_port),
            "SENSOR_GCS_SIDE_BASE_PORT": str(self.gcs_side_base_port),
            "SENSOR_DRONE_HOST": self.host,
            "SENSOR_DRONE_BASE_PORT": str(self.drone_base_port),
            "SENSOR_GCS_HOST": self.host,
            "SENSOR_GCS_PORT": str(self.gcs_port),
            "SENSOR_GCS_SYS_IDS": str(self.gcs_sys_id),
        }

    @property
    def drone_sys_ids(self) -> list[int]:
        return [i + 1 for i in range(self.drones)]


@dataclass(frozen=True)
class E2eConfig:
    target: Target = Target.LOCAL
    topology: Topology = field(default_factory=Topology)
    # Attack runs (NFR-1: p95 over 20 runs per attack type).
    attack_types: tuple[str, ...] = ATTACK_TYPES
    runs_per_type: int = 20
    attack_s: float = 4.0  # attack phase per run
    gap_s: float = 3.0  # quiet time after each run (windows clear, the agent catches up)
    first_attacker_port: int = 15000  # run i uses first_attacker_port + i (a new sender per run)
    seed: int = 7000  # run i uses seed + i
    # Normal flight with no attack (false alarms per hour).
    normal_min: float = 10.0
    # Resilience (NFR-10): each service is down this long while traffic flows.
    outage_s: float = 5.0
    # Load (NFR-7): a flood through the proxy, with WebSocket clients, one of them slow.
    load_rate_hz: float = 1200.0
    load_s: float = 30.0
    ws_clients: int = 10
    # Approve one agent block request per attack type and check enforcement (M-7, M-8, M-12).
    approve_per_type: int = 1
    # Stack and outputs.
    model_dir: Path = ROOT / "models" / "current"
    database_url: str = ""  # local: a PostgreSQL server where a throw-away database is created
    work_dir: Path = ROOT / "e2e" / ".work"
    results_dir: Path = ROOT / "e2e" / "results"
    report: Path | None = ROOT / "docs" / "evaluation.md"
    figures_dir: Path = ROOT / "docs" / "img" / "eval"
    keep: bool = False  # keep the database and logs after the run
    quick: bool = False
    # Analyst: the offline reference provider, or a live LLM sample (needs ANTHROPIC_API_KEY).
    llm: str = "reference"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, *, quick: bool = False) -> E2eConfig:
        e = os.environ if env is None else env

        def get(key: str, default: str) -> str:
            value = e.get(key, "").strip()
            return value or default

        cfg = cls(
            target=Target(get("E2E_TARGET", "local")),
            database_url=get("E2E_DATABASE_URL", e.get("TEST_DATABASE_URL", "")),
            model_dir=Path(get("E2E_MODEL_DIR", str(ROOT / "models" / "current"))),
            keep=get("E2E_KEEP", "false").lower() in ("1", "true", "yes"),
            llm=get("E2E_LLM", "reference").lower(),
        )
        if quick:
            cfg = replace(cfg, runs_per_type=3, normal_min=2.0, load_s=10.0, quick=True)
        if cfg.llm == "live":  # a sample: every investigation is a paid LLM call
            cfg = replace(cfg, runs_per_type=1, normal_min=0.0, load_s=0.0)
        overrides = {
            "runs_per_type": int(get("E2E_RUNS", str(cfg.runs_per_type))),
            "normal_min": float(get("E2E_NORMAL_MIN", str(cfg.normal_min))),
            "load_rate_hz": float(get("E2E_LOAD_RATE_HZ", str(cfg.load_rate_hz))),
            "load_s": float(get("E2E_LOAD_S", str(cfg.load_s))),
        }
        cfg = replace(cfg, **overrides)
        cfg.validate()
        return cfg

    def validate(self) -> None:
        if self.llm not in ("reference", "live"):
            raise ValueError("E2E_LLM must be 'reference' or 'live'")
        if self.runs_per_type < 1:
            raise ValueError("E2E_RUNS must be >= 1")
        if self.normal_min < 0 or self.load_s < 0:
            raise ValueError("E2E_NORMAL_MIN and E2E_LOAD_S must be >= 0")
        unknown = set(self.attack_types) - set(ATTACK_TYPES)
        if unknown:
            raise ValueError(f"unknown attack types: {sorted(unknown)}")
        n_runs = len(self.attack_types) * self.runs_per_type
        if self.first_attacker_port + n_runs + 10 > 65535:
            raise ValueError("too many runs for the attacker port range")

    def planned_s(self) -> float:
        """Rough wall time of the traffic phases (the normal flight is generated for this long)."""
        runs = len(self.attack_types) * self.runs_per_type * (self.attack_s + self.gap_s + 0.5)
        approvals = len(self.attack_types) * self.approve_per_type * 15
        resilience = 3 * (self.outage_s + 40)
        return runs + approvals + self.normal_min * 60 + resilience + self.load_s + 120
