"""Inline MAVLink UDP proxy: one socket pair per drone link (ADR-0003).

drone side (listen_port)   <- PX4 instance (and anything sending "as a drone") -> to the GCS
GCS side   (gcs_side_port) <- the GCS (and anything sending "as a GCS")         -> to the drone

The hot path only reads MAVLink headers when a block is active, forwards with ``sendto``, and hands
a copy to ``on_packet`` (bounded queues for publishing and PCAP). It never awaits I/O.
"""

from __future__ import annotations

import asyncio
import logging
import socket
import time
from collections.abc import Callable
from functools import partial
from typing import Any

from dronenet_common import Direction
from dronenet_common.clock import AnchoredClock
from sensor.config import DroneLink, SensorConfig
from sensor.control import Blocklist
from sensor.decode import RawPacket
from sensor.header import sender_sys_ids
from sensor.metrics import Metrics

log = logging.getLogger("sensor.proxy")


class _Side(asyncio.DatagramProtocol):
    def __init__(self, on_datagram: Callable[[bytes, Any], None]) -> None:
        self.on_datagram = on_datagram

    def datagram_received(self, data: bytes, addr: Any) -> None:
        self.on_datagram(data, addr)

    def error_received(self, exc: Exception) -> None:
        # ICMP port unreachable when the peer (PX4 or GCS) is not running yet: harmless.
        log.debug("UDP error", extra={"error": str(exc)})


class Proxy:
    def __init__(
        self,
        cfg: SensorConfig,
        blocklist: Blocklist,
        on_packet: Callable[[RawPacket], None],
        metrics: Metrics,
        clock: AnchoredClock,
    ) -> None:
        self.cfg = cfg
        self.blocklist = blocklist
        self.on_packet = on_packet
        self.metrics = metrics
        self.clock = clock
        self._transports: dict[int, tuple[asyncio.DatagramTransport, asyncio.DatagramTransport]] = (
            {}
        )

    @property
    def started(self) -> bool:
        return len(self._transports) == len(self.cfg.links)

    def bound_ports(self, drone_id: int) -> tuple[int, int]:
        """Actual (drone side, GCS side) ports — useful when configured with port 0."""
        drone_tr, gcs_tr = self._transports[drone_id]
        return drone_tr.get_extra_info("sockname")[1], gcs_tr.get_extra_info("sockname")[1]

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        for link in self.cfg.links:
            drone_tr, _ = await loop.create_datagram_endpoint(
                lambda link=link: _Side(partial(self._from_drone_side, link)),
                local_addr=(self.cfg.listen_host, link.listen_port),
            )
            gcs_tr, _ = await loop.create_datagram_endpoint(
                lambda link=link: _Side(partial(self._from_gcs_side, link)),
                local_addr=(self.cfg.listen_host, link.gcs_side_port),
            )
            self._transports[link.drone_id] = (drone_tr, gcs_tr)
            rcvbuf = [self._set_rcvbuf(tr) for tr in (drone_tr, gcs_tr)]
            log.info(
                "proxy link up",
                extra={
                    "drone_id": link.drone_id,
                    "drone_side_port": drone_tr.get_extra_info("sockname")[1],
                    "gcs_side_port": gcs_tr.get_extra_info("sockname")[1],
                    "drone": f"{link.drone_host}:{link.drone_port}",
                    "gcs": f"{self.cfg.gcs_host}:{self.cfg.gcs_port}",
                    "rcvbuf_bytes": rcvbuf,
                },
            )

    def _set_rcvbuf(self, tr: asyncio.DatagramTransport) -> int:
        """Request a large receive buffer so bursts survive short loop stalls; returns its size.

        Linux doubles the requested value for bookkeeping and caps it at net.core.rmem_max
        (see the sensor README).
        """
        sock: socket.socket = tr.get_extra_info("socket")
        if self.cfg.socket_rcvbuf > 0:
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, self.cfg.socket_rcvbuf)
            except OSError as exc:
                log.warning("could not set SO_RCVBUF", extra={"error": str(exc)})
        effective = int(sock.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF))
        if effective < self.cfg.socket_rcvbuf:
            log.warning(
                "UDP receive buffer smaller than requested: raise net.core.rmem_max",
                extra={"requested": self.cfg.socket_rcvbuf, "effective": effective},
            )
        return effective

    def close(self) -> None:
        for drone_tr, gcs_tr in self._transports.values():
            drone_tr.close()
            gcs_tr.close()
        self._transports.clear()

    def _from_drone_side(self, link: DroneLink, data: bytes, addr: Any) -> None:
        _drone_tr, gcs_tr = self._transports[link.drone_id]
        self._handle(link, data, addr, gcs_tr, self.cfg.gcs_endpoint, Direction.DRONE_TO_GCS)

    def _from_gcs_side(self, link: DroneLink, data: bytes, addr: Any) -> None:
        drone_tr, _gcs_tr = self._transports[link.drone_id]
        self._handle(link, data, addr, drone_tr, link.drone_endpoint, Direction.GCS_TO_DRONE)

    def _handle(
        self,
        link: DroneLink,
        data: bytes,
        addr: Any,
        out: asyncio.DatagramTransport,
        dest: tuple[str, int],
        direction: Direction,
    ) -> None:
        recv_mono = time.monotonic()
        ts = self.clock.now()
        src = (addr[0], addr[1])
        if self.blocklist:
            block = self.blocklist.match(src, lambda: sender_sys_ids(data), ts)
            if block is not None:
                self.blocklist.record_drop(block)
                return
        out.sendto(data, dest)
        self.metrics.inc("forwarded_total")
        self.metrics.forward_latency.add((time.monotonic() - recv_mono) * 1000)
        self.on_packet(RawPacket(data, ts, recv_mono, link.drone_id, src, dest, direction))
