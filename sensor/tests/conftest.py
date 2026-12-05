"""Shared helpers: fixture loading, frame builders, free UDP ports, UDP peers."""

from __future__ import annotations

import asyncio
import json
import socket
from pathlib import Path
from typing import Any

import pytest
from pymavlink.dialects.v20 import common as mavlink

from sensor.config import DroneLink, SensorConfig

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "fixtures" / "synthetic_normal_3drones.jsonl"


def fixture_lines() -> list[dict[str, Any]]:
    return [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines()]


def heartbeat(sys_id: int = 1, comp_id: int = 1, seq: int = 0) -> bytes:
    enc = mavlink.MAVLink(None, srcSystem=sys_id, srcComponent=comp_id)
    enc.seq = seq
    return bytes(enc.heartbeat_encode(2, 12, 81, 65536, 3).pack(enc))


def command_long(
    sys_id: int = 42, comp_id: int = 1, target: int = 1, signed: bool = False
) -> bytes:
    enc = mavlink.MAVLink(None, srcSystem=sys_id, srcComponent=comp_id)
    if signed:
        enc.signing.secret_key = b"k" * 32
        enc.signing.sign_outgoing = True
        enc.signing.link_id = 1
        enc.signing.timestamp = 1
    # MAV_CMD_COMPONENT_ARM_DISARM (400), param1 = 0 (disarm), param2 = 21196 (force)
    return bytes(enc.command_long_encode(target, 1, 400, 0, 0, 21196, 0, 0, 0, 0, 0).pack(enc))


def free_udp_ports(n: int) -> list[int]:
    socks, ports = [], []
    for _ in range(n):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", 0))
        socks.append(s)
        ports.append(s.getsockname()[1])
    for s in socks:
        s.close()
    return ports


class UdpPeer(asyncio.DatagramProtocol):
    """A fake PX4 instance, GCS or attacker on loopback."""

    def __init__(self) -> None:
        self.received: asyncio.Queue[tuple[bytes, tuple[str, int]]] = asyncio.Queue()
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: Any) -> None:
        self.received.put_nowait((data, (addr[0], addr[1])))

    @property
    def port(self) -> int:
        assert self.transport is not None
        return self.transport.get_extra_info("sockname")[1]

    def send(self, data: bytes, port: int) -> None:
        assert self.transport is not None
        self.transport.sendto(data, ("127.0.0.1", port))

    async def recv(self, timeout: float = 2.0) -> tuple[bytes, tuple[str, int]]:
        return await asyncio.wait_for(self.received.get(), timeout)

    async def expect_nothing(self, wait: float = 0.3) -> None:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(self.received.get(), wait)

    def close(self) -> None:
        if self.transport:
            self.transport.close()


async def udp_peer(port: int = 0) -> UdpPeer:
    loop = asyncio.get_running_loop()
    _, proto = await loop.create_datagram_endpoint(UdpPeer, local_addr=("127.0.0.1", port))
    return proto


def make_config(
    n_drones: int, gcs_port: int, drone_ports: list[int], **overrides: Any
) -> SensorConfig:
    proxy_ports = free_udp_ports(2 * n_drones)
    links = tuple(
        DroneLink(
            drone_id=i + 1,
            listen_port=proxy_ports[2 * i],
            drone_host="127.0.0.1",
            drone_port=drone_ports[i],
            gcs_side_port=proxy_ports[2 * i + 1],
        )
        for i in range(n_drones)
    )
    return SensorConfig(
        links=links, listen_host="127.0.0.1", gcs_host="127.0.0.1", gcs_port=gcs_port, **overrides
    )


@pytest.fixture
def lines() -> list[dict[str, Any]]:
    return fixture_lines()
