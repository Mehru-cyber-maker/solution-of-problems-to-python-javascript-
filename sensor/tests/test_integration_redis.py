"""Whole sensor (``sensor.__main__.run``) against a real redis-server on loopback.

Covers: publish to mav:messages, health endpoints, block via mav:control, fail open when Redis dies
(NFR-9: 0 forwarding loss) and publishing resuming after Redis returns (≤ 5 s).
Skipped when no ``redis-server`` binary is installed.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import time
import uuid
from collections.abc import AsyncIterator, Iterator

import pytest
from redis.asyncio import Redis

from dronenet_common import Control, streams
from sensor.__main__ import run
from tests.conftest import UdpPeer, command_long, free_udp_ports, heartbeat, make_config, udp_peer

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("redis-server") is None, reason="redis-server not installed"),
]


class RedisServer:
    def __init__(self, port: int) -> None:
        self.port = port
        self.proc: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        self.proc = subprocess.Popen(
            [
                "redis-server",
                "--port",
                str(self.port),
                "--bind",
                "127.0.0.1",
                "--save",
                "",
                "--appendonly",
                "no",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if (
                subprocess.run(
                    ["redis-cli", "-p", str(self.port), "ping"], capture_output=True, check=False
                ).stdout.strip()
                == b"PONG"
            ):
                return
            time.sleep(0.05)
        raise RuntimeError("redis-server did not start")

    def stop(self) -> None:
        if self.proc:
            self.proc.terminate()
            self.proc.wait(5)
            self.proc = None


@pytest.fixture
def redis_server() -> Iterator[RedisServer]:
    server = RedisServer(free_udp_ports(1)[0])
    server.start()
    yield server
    server.stop()


async def http_get(port: int, path: str) -> tuple[int, str]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(f"GET {path} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
    await writer.drain()
    raw = (await reader.read()).decode()
    writer.close()
    head, _, body = raw.partition("\r\n\r\n")
    return int(head.split()[1]), body


def metric(text: str, name: str) -> float:
    for line in text.splitlines():
        if line.startswith(f"sensor_{name} "):
            return float(line.split()[1])
    raise KeyError(name)


async def eventually(check, timeout: float = 5.0, every: float = 0.05):  # type: ignore[no-untyped-def]
    deadline = time.monotonic() + timeout
    while True:
        result = await check()
        if result or time.monotonic() > deadline:
            return result
        await asyncio.sleep(every)


@pytest.fixture
async def sensor(redis_server: RedisServer) -> AsyncIterator[tuple[object, ...]]:
    drone, gcs, attacker = await udp_peer(), await udp_peer(), await udp_peer()
    metrics_port = free_udp_ports(1)[0]
    cfg = make_config(
        1,
        gcs.port,
        [drone.port],
        redis_url=f"redis://127.0.0.1:{redis_server.port}/0",
        pcap_enabled=False,
        metrics_port=metrics_port,
    )
    stop = asyncio.Event()
    task = asyncio.create_task(run(cfg, stop))

    async def ready() -> bool:
        try:
            return (await http_get(metrics_port, "/healthz"))[0] == 200
        except OSError:
            return False

    assert await eventually(ready)
    client = Redis(port=redis_server.port)
    yield cfg, drone, gcs, attacker, client, metrics_port, redis_server
    stop.set()
    await asyncio.wait_for(task, 10)
    await client.aclose()
    for peer in (drone, gcs, attacker):
        peer.close()


async def test_end_to_end_publish_block_and_fail_open(sensor: tuple[object, ...]) -> None:
    cfg, drone, gcs, attacker, client, metrics_port, redis_server = sensor
    assert isinstance(drone, UdpPeer)
    assert isinstance(gcs, UdpPeer)
    assert isinstance(attacker, UdpPeer)
    assert isinstance(client, Redis)
    assert isinstance(redis_server, RedisServer)
    link = cfg.links[0]  # type: ignore[attr-defined]

    # 0. ready as soon as Redis answers, before any traffic (the control follower's read counts)
    async def ready_without_traffic() -> bool:
        return (await http_get(metrics_port, "/readyz"))[0] == 200  # type: ignore[arg-type]

    assert await eventually(ready_without_traffic, timeout=3)
    assert await client.xlen(streams.MESSAGES) == 0

    # 1. normal traffic is forwarded and published, contract-valid
    for seq in range(20):
        drone.send(heartbeat(seq=seq), link.listen_port)
    for _ in range(20):
        await gcs.recv()

    async def published_20() -> bool:
        return await client.xlen(streams.MESSAGES) == 20

    assert await eventually(published_20)
    _id, fields = (await client.xrange(streams.MESSAGES, count=1))[0]
    assert json.loads(fields[b"data"])["drone_id"] == 1
    status, body = await http_get(metrics_port, "/readyz")  # type: ignore[arg-type]
    assert status == 200
    assert json.loads(body) == {"ready": True, "proxy": True, "redis": True}

    # 2. an approved block in mav:control is enforced within 1 s (NFR-5)
    attack = command_long(sys_id=42)
    attacker.send(attack, link.gcs_side_port)
    await drone.recv()
    now = time.time()
    block = Control.model_validate(
        {
            "schema_version": 1,
            "control_id": str(uuid.uuid4()),
            "action": "block_sender",
            "approval_id": str(uuid.uuid4()),
            "match": {"src_ip": "127.0.0.1", "src_port": attacker.port, "sys_id": 42},
            "expires_at": now + 3600,
            "ts": now,
        }
    )
    t0 = time.monotonic()
    await client.xadd(streams.CONTROL, streams.encode_entry(block))

    async def attack_dropped() -> bool:
        attacker.send(attack, link.gcs_side_port)
        try:
            await drone.recv(timeout=0.1)
            return False
        except TimeoutError:
            return True

    assert await eventually(attack_dropped, timeout=3)
    assert time.monotonic() - t0 < 1.5  # < 1 s plus one 100 ms probe
    _, text = await http_get(metrics_port, "/metrics")  # type: ignore[arg-type]
    assert metric(text, "blocked_total") >= 1

    # 3. Redis dies: forwarding goes on with zero loss (fail open)
    redis_server.stop()
    for seq in range(30):
        drone.send(heartbeat(seq=seq), link.listen_port)
    for _ in range(30):
        await gcs.recv()

    async def not_ready() -> bool:
        return (await http_get(metrics_port, "/readyz"))[0] == 503  # type: ignore[arg-type]

    assert await eventually(not_ready)

    # 4. Redis returns (empty): publishing resumes within 5 s
    redis_server.start()
    t_back = time.monotonic()
    fresh = Redis(port=redis_server.port)

    async def resumed() -> bool:
        drone.send(heartbeat(seq=99), link.listen_port)
        await gcs.recv()
        return await fresh.xlen(streams.MESSAGES) > 0

    assert await eventually(resumed, timeout=6, every=0.2)
    assert time.monotonic() - t_back <= 5.0
    await fresh.aclose()
