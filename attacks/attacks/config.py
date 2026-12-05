"""Simulator configuration: hard caps (FR-12) and the sensor injection port map (ADR-0003).

Caps come from the environment and bound every scenario regardless of what the YAML asks for:
``ATTACK_MAX_RATE_HZ`` and ``ATTACK_MAX_DURATION_S``. The port map mirrors the sensor so injected
traffic flows through the proxy exactly as in the demo:

- pose **as a GCS** (reach drone ``i``): send to proxy GCS side ``SENSOR_GCS_SIDE_BASE_PORT + i``
- pose **as a drone** (reach the GCS): send to proxy drone side ``SENSOR_LISTEN_BASE_PORT + i``

where drone ``i`` (0-based) has ``sys_id = i + 1``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from os import environ


class PreludeMode(StrEnum):
    """How the normal-flight prelude is produced (``ATTACK_PRELUDE_MODE`` / ``--prelude``).

    - ``live``: real PX4 SITL and a GCS are running; their traffic *is* the normal flight, so the
      runner only waits ``normal_prelude_s`` and sends nothing (it must not bind their ports).
    - ``synthetic``: no real endpoints (tests, fake SITL); the runner generates normal flight from
      the legitimate drone and GCS ports.
    - ``auto``: ``live`` if any legitimate port is already bound on the target host, else
      ``synthetic``.
    """

    AUTO = "auto"
    LIVE = "live"
    SYNTHETIC = "synthetic"


class Role(StrEnum):
    """Which endpoint the attacker impersonates, which fixes the destination proxy port."""

    AS_GCS = "as_gcs"  # reach the drone
    AS_DRONE = "as_drone"  # reach the GCS


@dataclass(frozen=True)
class AttackConfig:
    host: str = "127.0.0.1"
    drones: int = 3
    listen_base_port: int = 14540  # proxy drone side (reach the GCS)
    gcs_side_base_port: int = 14560  # proxy GCS side (reach the drone)
    drone_base_port: int = 14580  # PX4's own port, the legitimate drone source port
    gcs_port: int = 14550  # the GCS's own port, the legitimate GCS source port
    redis_url: str = "redis://localhost:6379/0"
    max_rate_hz: float = 200.0
    max_duration_s: float = 120.0
    extra_allowed_cidr: tuple[str, ...] = field(default_factory=tuple)
    prelude_mode: PreludeMode = PreludeMode.AUTO

    def dest_port(self, role: Role, target_sys_id: int) -> int:
        """The proxy port a frame for ``target_sys_id`` must be sent to for the given role."""
        index = target_sys_id - 1
        if not 0 <= index < self.drones:
            raise ValueError(
                f"target_sys_id {target_sys_id} is not one of the {self.drones} simulated drones"
            )
        base = self.gcs_side_base_port if role is Role.AS_GCS else self.listen_base_port
        return base + index

    def legitimate_src_port(self, role: Role, target_sys_id: int) -> int:
        """Source port a *benign* endpoint would use: the GCS (14550) or a
        drone's own port (14580+i)."""
        if role is Role.AS_GCS:
            return self.gcs_port
        return self.drone_base_port + (target_sys_id - 1)

    def legitimate_ports(self) -> list[int]:
        """Every port a real endpoint owns: each drone's own port, then the GCS port."""
        return [self.drone_base_port + i for i in range(self.drones)] + [self.gcs_port]

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> AttackConfig:
        e = environ if env is None else env

        def get(key: str, default: str) -> str:
            return e.get(key, default)

        extra = tuple(c.strip() for c in get("ATTACK_ALLOWED_CIDR", "").split(",") if c.strip())
        return cls(
            host=get("ATTACK_TARGET_HOST", "127.0.0.1"),
            drones=int(get("SENSOR_DRONES", "3")),
            listen_base_port=int(get("SENSOR_LISTEN_BASE_PORT", "14540")),
            gcs_side_base_port=int(get("SENSOR_GCS_SIDE_BASE_PORT", "14560")),
            drone_base_port=int(get("SENSOR_DRONE_BASE_PORT", "14580")),
            gcs_port=int(get("SENSOR_GCS_PORT", "14550")),
            redis_url=get("REDIS_URL", "redis://localhost:6379/0"),
            max_rate_hz=float(get("ATTACK_MAX_RATE_HZ", "200")),
            max_duration_s=float(get("ATTACK_MAX_DURATION_S", "120")),
            extra_allowed_cidr=extra,
            prelude_mode=PreludeMode(get("ATTACK_PRELUDE_MODE", "auto").strip().lower()),
        )
