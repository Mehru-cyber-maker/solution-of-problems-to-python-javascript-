"""Sensor configuration from environment variables (see .env.example, ADR-0003).

Port map for drone link i (0-based), defaults matching PX4 multi-instance SITL:
- PX4 instance i sends from 127.0.0.1:(14580 + i) to the proxy's drone side   :(14540 + i)
- the proxy forwards to the GCS at 127.0.0.1:14550 from its GCS side          :(14560 + i)
Drone i has sys_id = i + 1 (PX4 default: MAV_SYS_ID = instance + 1).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field


@dataclass(frozen=True)
class DroneLink:
    drone_id: int
    listen_port: int  # proxy drone side: PX4 sends here
    drone_host: str
    drone_port: int  # PX4's own port: replies from the GCS go here
    gcs_side_port: int  # proxy GCS side: the GCS sees the drone at this port

    @property
    def drone_endpoint(self) -> tuple[str, int]:
        return (self.drone_host, self.drone_port)


@dataclass(frozen=True)
class SensorConfig:
    links: tuple[DroneLink, ...]
    listen_host: str = (
        "127.0.0.1"  # loopback by default (NFR-17); 0.0.0.0 only if PX4 runs elsewhere
    )
    gcs_host: str = "127.0.0.1"
    gcs_port: int = 14550
    gcs_sys_ids: frozenset[int] = frozenset({255})
    redis_url: str = "redis://localhost:6379/0"
    stream_maxlen: int = 1_000_000
    queue_max: int = 20_000
    socket_rcvbuf: int = 4 * 1024 * 1024  # bytes; Linux caps it at net.core.rmem_max
    publish_batch: int = 500
    include_raw_hex: bool = True
    pcap_enabled: bool = True
    pcap_dir: str = "/tmp/dronenet-pcaps"  # noqa: S108 — local spool before upload, overridable
    pcap_rotate_s: float = 60.0
    pcap_rotate_bytes: int = 50 * 1024 * 1024
    pcap_max_local_files: int = 20
    minio_endpoint: str = "http://localhost:9000"
    minio_access_key: str = ""
    minio_secret_key: str = field(default="", repr=False)
    minio_bucket: str = "pcaps"
    metrics_host: str = "127.0.0.1"
    metrics_port: int = 9101

    @property
    def gcs_endpoint(self) -> tuple[str, int]:
        return (self.gcs_host, self.gcs_port)

    @property
    def drone_sys_ids(self) -> frozenset[int]:
        return frozenset(link.drone_id for link in self.links)

    @property
    def protected_endpoints(self) -> frozenset[tuple[str, int]]:
        """Endpoints that may never be blocked (FR-6): the GCS and every drone."""
        return frozenset({self.gcs_endpoint} | {link.drone_endpoint for link in self.links})

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> SensorConfig:
        e = os.environ if env is None else env

        def get(name: str, default: str) -> str:
            return e.get(name, default)

        drones = int(get("SENSOR_DRONES", "3"))
        listen_base = int(get("SENSOR_LISTEN_BASE_PORT", "14540"))
        drone_base = int(get("SENSOR_DRONE_BASE_PORT", "14580"))
        gcs_side_base = int(get("SENSOR_GCS_SIDE_BASE_PORT", "14560"))
        drone_host = get("SENSOR_DRONE_HOST", "127.0.0.1")
        if not 1 <= drones <= 32:
            raise ValueError("SENSOR_DRONES must be between 1 and 32")
        links = tuple(
            DroneLink(
                drone_id=i + 1,
                listen_port=listen_base + i,
                drone_host=drone_host,
                drone_port=drone_base + i,
                gcs_side_port=gcs_side_base + i,
            )
            for i in range(drones)
        )
        return cls(
            links=links,
            listen_host=get("SENSOR_LISTEN_HOST", "127.0.0.1"),
            gcs_host=get("SENSOR_GCS_HOST", "127.0.0.1"),
            gcs_port=int(get("SENSOR_GCS_PORT", "14550")),
            gcs_sys_ids=frozenset(
                int(x) for x in get("SENSOR_GCS_SYS_IDS", "255").split(",") if x.strip()
            ),
            redis_url=get("REDIS_URL", "redis://localhost:6379/0"),
            stream_maxlen=int(get("STREAM_MAXLEN_MESSAGES", "1000000")),
            queue_max=int(get("SENSOR_QUEUE_MAX", "20000")),
            socket_rcvbuf=int(get("SENSOR_SOCKET_RCVBUF", str(4 * 1024 * 1024))),
            publish_batch=int(get("SENSOR_PUBLISH_BATCH", "500")),
            include_raw_hex=get("SENSOR_RAW_HEX", "true").lower() == "true",
            pcap_enabled=get("SENSOR_PCAP_ENABLED", "true").lower() == "true",
            pcap_dir=get("SENSOR_PCAP_DIR", "/tmp/dronenet-pcaps"),  # noqa: S108
            pcap_rotate_s=float(get("SENSOR_PCAP_ROTATE_S", "60")),
            pcap_rotate_bytes=int(get("SENSOR_PCAP_ROTATE_MB", "50")) * 1024 * 1024,
            pcap_max_local_files=int(get("SENSOR_PCAP_MAX_LOCAL_FILES", "20")),
            minio_endpoint=get("MINIO_ENDPOINT", "http://localhost:9000"),
            minio_access_key=get("MINIO_ROOT_USER", ""),
            minio_secret_key=get("MINIO_ROOT_PASSWORD", ""),
            minio_bucket=get("MINIO_BUCKET_PCAPS", "pcaps"),
            metrics_host=get("SENSOR_METRICS_HOST", "127.0.0.1"),
            metrics_port=int(get("SENSOR_METRICS_PORT", "9101")),
        )
