"""scripts/gcs_fly.py (through the real proxy) and scripts/record_fixture.py (valid JSONL)."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import socket
import sys
import uuid
from pathlib import Path
from types import ModuleType
from typing import Any

import fakeredis
import pytest
from pymavlink.dialects.v20 import common as mavlink

from dronenet_common import streams
from dronenet_common.clock import AnchoredClock
from sensor.control import Blocklist
from sensor.metrics import Metrics
from sensor.proxy import Proxy
from tests.conftest import fixture_lines, make_config, udp_peer

ROOT = Path(__file__).resolve().parents[2]


def load_script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        f"scripts_{name}", ROOT / "scripts" / f"{name}.py"
    )
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"scripts_{name}"] = module  # dataclasses look their module up in sys.modules
    spec.loader.exec_module(module)
    return module


class FakePx4(asyncio.DatagramProtocol):
    """Sends 5 Hz HEARTBEATs to its proxy port and ACKs every COMMAND_LONG it receives."""

    def __init__(self, sys_id: int, proxy_port: int, accept: bool = True) -> None:
        self.sys_id, self.proxy_port, self.accept = sys_id, proxy_port, accept
        self.mav = mavlink.MAVLink(None, srcSystem=sys_id, srcComponent=1)
        self.commands: list[int] = []
        self.gcs_heartbeats = 0
        self.transport: Any = None

    def connection_made(self, transport: Any) -> None:
        self.transport = transport

    def send(self, msg: Any) -> None:
        self.transport.sendto(msg.pack(self.mav), ("127.0.0.1", self.proxy_port))
        self.mav.seq = (self.mav.seq + 1) % 256

    def datagram_received(self, data: bytes, addr: Any) -> None:
        for msg in self.mav.parse_buffer(data) or []:
            if msg.get_type() == "COMMAND_LONG" and msg.target_system == self.sys_id:
                self.commands.append(msg.command)
                result = mavlink.MAV_RESULT_ACCEPTED if self.accept else mavlink.MAV_RESULT_DENIED
                self.send(self.mav.command_ack_encode(msg.command, result))
            elif msg.get_type() == "HEARTBEAT" and msg.get_srcSystem() == 255:
                self.gcs_heartbeats += 1

    async def beat(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            self.send(self.mav.heartbeat_encode(2, 12, 81, 0, 3))
            await asyncio.sleep(0.2)


@pytest.mark.parametrize("accept", [True, False])
async def test_gcs_fly_arms_takes_off_and_lands_every_drone_through_the_proxy(accept: bool) -> None:
    gcs_fly = load_script("gcs_fly")
    gcs_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    gcs_sock.bind(("127.0.0.1", 0))
    drone_peers = [await udp_peer() for _ in range(3)]  # reserve ports for the fake PX4s
    ports = [p.port for p in drone_peers]
    for p in drone_peers:
        p.close()
    cfg = make_config(3, gcs_sock.getsockname()[1], ports)
    proxy = Proxy(
        cfg, Blocklist(cfg.protected_endpoints), lambda _p: None, Metrics(), AnchoredClock()
    )
    await proxy.start()
    loop = asyncio.get_running_loop()
    px4s: list[FakePx4] = []
    for i, link in enumerate(cfg.links):
        _tr, px4 = await loop.create_datagram_endpoint(
            lambda i=i, link=link: FakePx4(i + 1, link.listen_port, accept),
            local_addr=("127.0.0.1", ports[i]),
        )
        px4s.append(px4)
    stop = asyncio.Event()
    beats = [asyncio.create_task(p.beat(stop)) for p in px4s]
    logs: list[str] = []
    try:
        gcs = gcs_fly.Gcs(gcs_sock, heartbeat_s=0.2, log=logs.append)
        code = await asyncio.to_thread(gcs_fly.fly, gcs, 3, hover=0.3, discover_timeout=5)
    finally:
        stop.set()
        await asyncio.gather(*beats)
        for p in px4s:
            p.transport.close()
        proxy.close()
        gcs_sock.close()

    # each drone's address is the proxy's GCS-side port for it: replies go back through the proxy
    assert gcs.drones == {
        i + 1: ("127.0.0.1", link.gcs_side_port) for i, link in enumerate(cfg.links)
    }
    assert all(p.gcs_heartbeats >= 1 for p in px4s)
    if accept:
        assert code == 0
        assert all(p.commands == [400, 22, 21] for p in px4s)
    else:  # denied arm: 3 tries, no takeoff, no land
        assert code == 1
        assert all(p.commands == [400, 400, 400] for p in px4s)
        assert any("failed" in line for line in logs)


def test_gcs_fly_reports_missing_drones() -> None:
    gcs_fly = load_script("gcs_fly")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    logs: list[str] = []
    try:
        assert (
            gcs_fly.fly(gcs_fly.Gcs(sock, log=logs.append), 3, hover=0, discover_timeout=0.3) == 1
        )
    finally:
        sock.close()
    assert "only 0 of 3 drones found" in logs[-1]


def _seed(redis: Any, n: int) -> list[dict[str, Any]]:
    msgs = [line["msg"] for line in fixture_lines()[:n]]
    for msg in msgs:
        redis.xadd(streams.MESSAGES, {"data": json.dumps(msg)})
    return msgs


def test_record_fixture_writes_contract_valid_lines(tmp_path: Path) -> None:
    rec = load_script("record_fixture")
    redis = fakeredis.FakeRedis()
    msgs = _seed(redis, 25)
    out = tmp_path / "rec.jsonl"
    n, reason = rec.record(redis, out, seconds=0.3, max_bytes=5_000_000, start_id="0-0")
    lines = [json.loads(line) for line in out.read_text().splitlines()]
    assert n == 25
    assert reason == "time limit reached"
    assert [line["msg"] for line in lines] == msgs
    assert [line["id"] for line in lines] == [e[0].decode() for e in redis.xrange(streams.MESSAGES)]


def test_record_fixture_stops_at_the_size_cap(tmp_path: Path) -> None:
    rec = load_script("record_fixture")
    redis = fakeredis.FakeRedis()
    _seed(redis, 25)
    out = tmp_path / "rec.jsonl"
    n, reason = rec.record(redis, out, seconds=5, max_bytes=3000, start_id="0-0")
    assert 0 < n < 25
    assert reason == "size limit reached"
    assert out.stat().st_size <= 3000


def test_record_fixture_rejects_invalid_entries(tmp_path: Path) -> None:
    rec = load_script("record_fixture")
    redis = fakeredis.FakeRedis()
    bad = fixture_lines()[0]["msg"] | {"drone_id": 0, "note": str(uuid.uuid4())}
    redis.xadd(streams.MESSAGES, {"data": json.dumps(bad)})
    with pytest.raises(Exception, match=r"drone_id|note|valid"):
        rec.record(redis, tmp_path / "x.jsonl", seconds=0.3, max_bytes=5_000_000, start_id="0-0")
