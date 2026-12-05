"""Proxy on loopback UDP: forwarding, 3 drones (FR-1), blocks (FR-4, FR-6), fail open (FR-5)."""

from __future__ import annotations

import asyncio
import socket
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest

from dronenet_common import Control, Direction
from dronenet_common.clock import AnchoredClock
from dronenet_common.schemas import validate
from sensor.config import SensorConfig
from sensor.control import Blocklist
from sensor.decode import Decoder, RawPacket
from sensor.metrics import Metrics
from sensor.proxy import Proxy
from sensor.publisher import Publisher
from tests.conftest import UdpPeer, command_long, heartbeat, make_config, udp_peer
from tests.test_publisher import BrokenRedis


@dataclass
class Rig:
    cfg: SensorConfig
    proxy: Proxy
    blocklist: Blocklist
    metrics: Metrics
    drones: list[UdpPeer]
    gcs: UdpPeer
    attacker: UdpPeer
    packets: list[RawPacket]

    def drone_side(self, drone_id: int) -> int:
        return self.proxy.bound_ports(drone_id)[0]

    def gcs_side(self, drone_id: int) -> int:
        return self.proxy.bound_ports(drone_id)[1]


@pytest.fixture
async def rig() -> AsyncIterator[Rig]:
    drones = [await udp_peer() for _ in range(3)]
    gcs, attacker = await udp_peer(), await udp_peer()
    cfg = make_config(3, gcs.port, [d.port for d in drones])
    metrics = Metrics()
    blocklist = Blocklist(cfg.protected_endpoints, metrics)
    packets: list[RawPacket] = []
    proxy = Proxy(cfg, blocklist, packets.append, metrics, AnchoredClock())
    await proxy.start()
    yield Rig(cfg, proxy, blocklist, metrics, drones, gcs, attacker, packets)
    proxy.close()
    for peer in [*drones, gcs, attacker]:
        peer.close()


async def test_forwards_drone_to_gcs_and_back_for_every_drone(rig: Rig) -> None:
    for i, drone in enumerate(rig.drones, start=1):
        frame = heartbeat(sys_id=i, seq=i)
        drone.send(frame, rig.drone_side(i))
        data, src = await rig.gcs.recv()
        assert data == frame
        assert src[1] == rig.gcs_side(i)  # the GCS sees drone i at the proxy's GCS-side port i
        reply = heartbeat(sys_id=255, comp_id=190, seq=i)
        rig.gcs.send(reply, rig.gcs_side(i))
        data, _ = await drone.recv()
        assert data == reply
    for other in rig.drones:
        assert other.received.empty()  # replies went only to the right drone
    assert rig.metrics.counters["forwarded_total"] == 6


async def test_handed_off_packets_carry_link_direction_and_endpoints(rig: Rig) -> None:
    rig.drones[1].send(heartbeat(sys_id=2), rig.drone_side(2))
    await rig.gcs.recv()
    rig.gcs.send(heartbeat(sys_id=255, comp_id=190), rig.gcs_side(2))
    await rig.drones[1].recv()
    up, down = rig.packets
    assert (up.drone_id, up.direction, up.src[1], up.dst) == (
        2,
        Direction.DRONE_TO_GCS,
        rig.drones[1].port,
        rig.cfg.gcs_endpoint,
    )
    assert (down.drone_id, down.direction, down.dst) == (
        2,
        Direction.GCS_TO_DRONE,
        rig.cfg.links[1].drone_endpoint,
    )
    for msg in Decoder().decode(up) + Decoder().decode(down):
        validate("mav_message", msg.to_json_dict())
    assert up.ts <= down.ts  # anchored clock never goes backwards


async def test_injected_command_reaches_the_drone_until_blocked(rig: Rig) -> None:
    attack = command_long(sys_id=42, target=1)
    rig.attacker.send(attack, rig.gcs_side(1))
    data, _ = await rig.drones[0].recv()
    assert data == attack  # without a block the proxy is transparent

    approval = Control.model_validate(
        {
            "schema_version": 1,
            "control_id": str(uuid.uuid4()),
            "action": "block_sender",
            "approval_id": str(uuid.uuid4()),
            "match": {"src_ip": "127.0.0.1", "src_port": rig.attacker.port, "sys_id": 42},
            "expires_at": rig.proxy.clock.now() + 3600,
            "ts": rig.proxy.clock.now(),
        }
    )
    assert rig.blocklist.apply(approval, rig.proxy.clock.now()) == "blocked"
    rig.attacker.send(attack, rig.gcs_side(1))
    await rig.drones[0].expect_nothing()
    assert rig.metrics.counters["blocked_total"] == 1

    # the real GCS and drone keep working while the attacker is blocked
    rig.gcs.send(heartbeat(sys_id=255, comp_id=190), rig.gcs_side(1))
    await rig.drones[0].recv()
    rig.drones[0].send(heartbeat(sys_id=1), rig.drone_side(1))
    await rig.gcs.recv()
    # the same attacker using another sys_id is not covered by this block (match is exact)
    rig.attacker.send(command_long(sys_id=43), rig.gcs_side(1))
    await rig.drones[0].recv()


async def test_blocked_packets_are_neither_forwarded_nor_published(rig: Rig) -> None:
    rig.blocklist.apply(
        Control.model_validate(
            {
                "schema_version": 1,
                "control_id": str(uuid.uuid4()),
                "action": "block_sender",
                "approval_id": str(uuid.uuid4()),
                "match": {"src_ip": "127.0.0.1", "src_port": rig.attacker.port, "sys_id": 42},
                "expires_at": rig.proxy.clock.now() + 3600,
                "ts": rig.proxy.clock.now(),
            }
        ),
        rig.proxy.clock.now(),
    )
    for _ in range(20):
        rig.attacker.send(heartbeat(sys_id=42), rig.drone_side(1))  # flood towards the GCS
    await rig.gcs.expect_nothing()
    assert rig.packets == []
    assert rig.metrics.counters["blocked_total"] == 20


async def test_forwarding_continues_when_redis_is_down(rig: Rig) -> None:
    """FR-5 / NFR-9: publishing fails, forwarding does not."""
    publisher = Publisher(BrokenRedis(), Decoder(), rig.metrics, queue_max=10)
    rig.proxy.on_packet = publisher.offer
    stop = asyncio.Event()
    task = asyncio.create_task(publisher.run(stop))
    for seq in range(50):
        rig.drones[0].send(heartbeat(seq=seq), rig.drone_side(1))
    for _ in range(50):
        await rig.gcs.recv()  # every packet arrives
    stop.set()
    await task
    assert rig.metrics.counters["forwarded_total"] == 50
    assert rig.metrics.counters["publish_dropped_total"] >= 40  # queue of 10 + failed batches
    assert rig.metrics.counters["published_total"] == 0


async def test_proxy_sockets_get_the_requested_receive_buffer() -> None:
    gcs, drone = await udp_peer(), await udp_peer()
    cfg = make_config(
        1, gcs.port, [drone.port], socket_rcvbuf=1024 * 1024
    )  # below rmem_max (4 MiB)
    proxy = Proxy(
        cfg, Blocklist(cfg.protected_endpoints), lambda _p: None, Metrics(), AnchoredClock()
    )
    await proxy.start()
    try:
        for tr in proxy._transports[1]:
            assert (
                tr.get_extra_info("socket").getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
                >= 1024 * 1024
            )
    finally:
        proxy.close()
        gcs.close()
        drone.close()
