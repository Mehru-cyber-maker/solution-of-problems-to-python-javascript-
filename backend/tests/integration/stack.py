"""The real services in one test process, for the Phase 6 acceptance tests.

- the sensor proxy (``sensor.__main__.run``) between a fake PX4 and a fake GCS on loopback UDP,
- the ML inference service (``ml.service.Service``) in a thread,
- the backend app (ASGI, with its stream consumers and, if asked, the agent trigger),

each connected to a redis-server running the compose ACL users as its own user (NFR-18), so the
real code paths are checked against the real permissions. The legitimate system is described to
ml and the backend with the same ``SENSOR_*`` variables compose sets. Nothing leaves 127.0.0.1.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import threading
import time
import urllib.request
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import redis
from pymavlink.dialects.v20 import common as mavlink

from app.config import BackendConfig
from sensor.config import DroneLink, SensorConfig
from tests.conftest import Api, FakeClock, free_port, make_api
from tests.integration.conftest import AclRedis

ATTACKER_SYS_ID = 42
GCS_SYS_ID = 255


class WallClock(FakeClock):
    """The services' real clock: the sensor enforces block expiry on wall time."""

    def __call__(self) -> float:
        return time.time()

    def advance(self, seconds: float) -> None:
        raise RuntimeError("the acceptance tests run on the wall clock")


# ── MAVLink peers (as in sensor/tests/conftest.py) ───────────────────────────────────────────────
def heartbeat(sys_id: int, seq: int = 0) -> bytes:
    enc = mavlink.MAVLink(None, srcSystem=sys_id, srcComponent=1)
    enc.seq = seq % 256
    return bytes(enc.heartbeat_encode(2, 12, 81, 65536, 3).pack(enc))


def command_long(sys_id: int, seq: int = 0, target: int = 1) -> bytes:
    """MAV_CMD_COMPONENT_ARM_DISARM (400), param1 = 0 (disarm), param2 = 21196 (force)."""
    enc = mavlink.MAVLink(None, srcSystem=sys_id, srcComponent=1)
    enc.seq = seq % 256
    return bytes(enc.command_long_encode(target, 1, 400, 0, 0, 21196, 0, 0, 0, 0, 0).pack(enc))


def src_sys_id(frame: bytes) -> int:
    return frame[5] if frame[0] == 0xFD else frame[3]  # MAVLink 2 / MAVLink 1 header


class UdpPeer(asyncio.DatagramProtocol):
    """A fake PX4 instance, GCS or attacker on loopback."""

    def __init__(self) -> None:
        self.received: asyncio.Queue[bytes] = asyncio.Queue()
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: Any) -> None:
        self.received.put_nowait(data)

    @property
    def port(self) -> int:
        assert self.transport is not None
        return int(self.transport.get_extra_info("sockname")[1])

    def send(self, data: bytes, port: int) -> None:
        assert self.transport is not None
        self.transport.sendto(data, ("127.0.0.1", port))

    def drain(self) -> list[int]:
        """The sys_ids of everything received so far (and forget it)."""
        out = []
        while not self.received.empty():
            out.append(src_sys_id(self.received.get_nowait()))
        return out

    def close(self) -> None:
        if self.transport:
            self.transport.close()


async def udp_peer() -> UdpPeer:
    loop = asyncio.get_running_loop()
    _, proto = await loop.create_datagram_endpoint(UdpPeer, local_addr=("127.0.0.1", 0))
    return proto


async def eventually(check: Any, timeout: float = 5.0, every: float = 0.05) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        result = await check()
        if result or time.monotonic() > deadline:
            return result
        await asyncio.sleep(every)


# ── timeline ─────────────────────────────────────────────────────────────────────────────────────
@dataclass
class Timeline:
    title: str
    events: list[tuple[float, str]] = field(default_factory=list)

    def mark(self, label: str, at: float | None = None) -> float:
        t = time.time() if at is None else at
        self.events.append((t, label))
        return t

    def render(self) -> str:
        t0 = min(t for t, _ in self.events)
        lines = [f"{self.title} (ms after the first event)"]
        lines += [f"  {1000 * (t - t0):9.1f}  {label}" for t, label in sorted(self.events)]
        return "\n".join(lines)


def stream_time(entry_id: str | bytes) -> float:
    """When Redis accepted an entry (its ID is milliseconds since the epoch)."""
    sid = entry_id.decode() if isinstance(entry_id, bytes) else entry_id
    return int(sid.split("-")[0]) / 1000


# ── the stack ────────────────────────────────────────────────────────────────────────────────────
@dataclass
class Stack:
    acl: AclRedis
    drone: UdpPeer
    gcs: UdpPeer
    attacker: UdpPeer
    sensor_cfg: SensorConfig
    admin_redis: redis.Redis
    api: Api | None = None

    @property
    def link(self) -> DroneLink:
        return self.sensor_cfg.links[0]

    @property
    def attacker_endpoint(self) -> dict[str, Any]:
        return {"src_ip": "127.0.0.1", "src_port": self.attacker.port, "sys_id": ATTACKER_SYS_ID}

    def env(self) -> dict[str, str]:
        """The legitimate system, as compose describes it to ml and the backend."""
        return {
            "SENSOR_DRONES": "1",
            "SENSOR_DRONE_HOST": "127.0.0.1",
            "SENSOR_DRONE_BASE_PORT": str(self.drone.port),
            "SENSOR_GCS_HOST": "127.0.0.1",
            "SENSOR_GCS_PORT": str(self.gcs.port),
            "SENSOR_GCS_SYS_IDS": str(GCS_SYS_ID),
        }

    # traffic
    def attack(self, n: int = 1, seq: int = 0) -> None:
        """Unsigned COMMAND_LONG (force disarm) from an unknown sys_id, injected as if from the
        GCS side so it reaches drone 1 through the proxy."""
        for i in range(n):
            self.attacker.send(command_long(ATTACKER_SYS_ID, seq + i), self.link.gcs_side_port)

    async def attacker_reaches_drone(self, wait: float = 0.1) -> tuple[bool, float]:
        """Send one attack frame; (did it arrive at the drone, when it was sent)."""
        self.drone.drain()
        sent = time.time()
        self.attack()
        await asyncio.sleep(wait)
        return ATTACKER_SYS_ID in self.drone.drain(), sent

    async def legitimate_traffic_flows(self, n: int = 5) -> bool:
        """Drone telemetry reaches the GCS and GCS traffic reaches the drone."""
        self.drone.drain()
        self.gcs.drain()
        for seq in range(n):
            self.drone.send(heartbeat(1, seq), self.link.listen_port)
            self.gcs.send(heartbeat(GCS_SYS_ID, seq), self.link.gcs_side_port)
        await asyncio.sleep(0.2)
        return self.gcs.drain().count(1) == n and self.drone.drain().count(GCS_SYS_ID) == n


def _sensor_ready(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/readyz", timeout=1) as r:
            return bool(json.loads(r.read()).get("ready"))
    except OSError:
        return False


@contextlib.asynccontextmanager
async def sensor_stack(acl: AclRedis, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Stack]:
    """Peers + the running sensor (as ACL user ``sensor``) on a flushed Redis."""
    from sensor.__main__ import run

    admin = redis.Redis.from_url(acl.url("admin"))
    admin.flushall()
    drone, gcs, attacker = await udp_peer(), await udp_peer(), await udp_peer()
    listen, gcs_side = free_port(), free_port()
    metrics_port = free_port()
    cfg = SensorConfig(
        links=(DroneLink(1, listen, "127.0.0.1", drone.port, gcs_side),),
        listen_host="127.0.0.1",
        gcs_host="127.0.0.1",
        gcs_port=gcs.port,
        gcs_sys_ids=frozenset({GCS_SYS_ID}),
        redis_url=acl.url("sensor"),
        pcap_enabled=False,
        metrics_port=metrics_port,
    )
    stop = asyncio.Event()
    task = asyncio.create_task(run(cfg, stop), name="sensor")
    stack = Stack(acl, drone, gcs, attacker, cfg, admin)
    for k, v in stack.env().items():
        monkeypatch.setenv(k, v)
    try:

        async def ready() -> bool:
            # /readyz turns true after the first successful XADD (as user sensor): send telemetry.
            drone.send(heartbeat(1), listen)
            return await asyncio.to_thread(_sensor_ready, metrics_port)

        assert await eventually(ready, timeout=10), "the sensor did not become ready"
        yield stack
    finally:
        stop.set()
        await asyncio.wait_for(task, 10)
        for peer in (drone, gcs, attacker):
            peer.close()
        admin.close()


@contextlib.asynccontextmanager
async def backend(stack: Stack, cfg: BackendConfig, **kwargs: Any) -> AsyncIterator[Api]:
    """The backend app as ACL user ``backend``, consuming the streams, on the wall clock."""
    from ml.config import MlConfig

    live = dataclasses.replace(
        cfg, redis_url=stack.acl.url("backend"), consumers_enabled=True, ws_enabled=False
    )
    gen = make_api(live, WallClock(), **kwargs)
    api = await gen.__anext__()
    api.state.feature_context = MlConfig.from_env().feature_context()  # the stack's topology
    stack.api = api
    try:
        yield api
    finally:
        stack.api = None
        with contextlib.suppress(StopAsyncIteration):
            await gen.__anext__()


@contextlib.contextmanager
def ml_service(stack: Stack, bundle_dir: Path) -> Iterator[Any]:
    """The inference service as ACL user ``ml``, in a thread, as ``python -m ml serve`` runs it."""
    from ml.bundle import ModelBundle
    from ml.config import MlConfig
    from ml.service import Service

    cfg = dataclasses.replace(
        MlConfig.from_env(),
        redis_url=stack.acl.url("ml"),
        model_dir=bundle_dir,
        consumer_name="it-ml",
        block_ms=100,
        settings_poll_s=0.2,
    )
    client = redis.Redis.from_url(cfg.redis_url)
    svc = Service(cfg, client, ModelBundle.load(bundle_dir))
    thread = threading.Thread(target=svc.run, name="ml", daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not svc.metrics.redis_up and time.monotonic() < deadline:
            time.sleep(0.02)
        assert svc.metrics.redis_up, "the ml service could not reach Redis"
        yield svc
    finally:
        svc.stop.set()
        thread.join(10)
        client.close()
