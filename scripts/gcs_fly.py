#!/usr/bin/env python3
"""A minimal scripted GCS (pymavlink, raw UDP) for flying PX4 SITL drones through the sensor proxy.

It listens where a GCS listens (UDP 14550), learns each drone's address from its HEARTBEATs (the
proxy's GCS-side port for that drone) and sends a 1 Hz GCS HEARTBEAT to every drone. Then, for each
drone: arm (MAV_CMD_COMPONENT_ARM_DISARM, 400) -> take off (MAV_CMD_NAV_TAKEOFF, 22) -> hover ->
land (MAV_CMD_NAV_LAND, 21). Each command waits for COMMAND_ACK and is retried up to 3 times.

This is the legitimate GCS traffic for normal-flight recordings (scripts/record_fixture.py). It is
not an attack tool and only answers drones that contacted it.

    python scripts/gcs_fly.py --drones 3 --hover 20
"""

from __future__ import annotations

import argparse
import math
import socket
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pymavlink.dialects.v20 import common as mavlink

GCS_SYS_ID, GCS_COMP_ID = 255, 190
NAN = math.nan


@dataclass
class Gcs:
    sock: socket.socket
    clock: Callable[[], float] = time.monotonic
    heartbeat_s: float = 1.0
    log: Callable[[str], None] = print
    drones: dict[int, tuple[str, int]] = field(default_factory=dict)
    acks: dict[tuple[int, int], int] = field(default_factory=dict)  # (sys_id, command) -> result
    mav: Any = None
    _next_hb: float = 0.0

    def __post_init__(self) -> None:
        self.mav = mavlink.MAVLink(None, srcSystem=GCS_SYS_ID, srcComponent=GCS_COMP_ID)
        self.mav.robust_parsing = True

    def _send(self, msg: Any, addr: tuple[str, int]) -> None:
        self.sock.sendto(msg.pack(self.mav), addr)
        self.mav.seq = (self.mav.seq + 1) % 256  # pack() does not advance seq

    def poll(self, timeout: float) -> None:
        """Receive for up to ``timeout`` seconds, sending GCS heartbeats when due."""
        deadline = self.clock() + timeout
        while True:
            now = self.clock()
            if now >= self._next_hb:
                hb = self.mav.heartbeat_encode(
                    mavlink.MAV_TYPE_GCS, mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0
                )
                for addr in self.drones.values():
                    self._send(hb, addr)
                self._next_hb = now + self.heartbeat_s
            remaining = deadline - now
            if remaining <= 0:
                return
            self.sock.settimeout(min(remaining, max(0.01, self._next_hb - now)))
            try:
                data, addr = self.sock.recvfrom(65535)
            except TimeoutError:
                continue
            for msg in self.mav.parse_buffer(data) or []:
                self._handle(msg, (addr[0], addr[1]))

    def _handle(self, msg: Any, addr: tuple[str, int]) -> None:
        sys_id = msg.get_srcSystem()
        kind = msg.get_type()
        if kind == "HEARTBEAT" and msg.type != mavlink.MAV_TYPE_GCS and sys_id not in self.drones:
            self.drones[sys_id] = addr
            self.log(f"drone {sys_id} at {addr[0]}:{addr[1]}")
        elif kind == "COMMAND_ACK":
            self.acks[(sys_id, msg.command)] = msg.result

    def discover(self, n: int, timeout: float) -> list[int]:
        deadline = self.clock() + timeout
        while len(self.drones) < n and self.clock() < deadline:
            self.poll(0.2)
        return sorted(self.drones)

    def command(
        self, sys_id: int, command: int, params: list[float], *, tries: int = 3, wait: float = 2.0
    ) -> bool:
        for attempt in range(tries):
            self.acks.pop((sys_id, command), None)
            msg = self.mav.command_long_encode(sys_id, 1, command, attempt, *params)
            self._send(msg, self.drones[sys_id])
            deadline = self.clock() + wait
            while self.clock() < deadline and (sys_id, command) not in self.acks:
                self.poll(0.1)
            result = self.acks.get((sys_id, command))
            if result == mavlink.MAV_RESULT_ACCEPTED:
                return True
            if result is not None:
                self.log(f"drone {sys_id}: command {command} result {result}, retrying")
        self.log(f"drone {sys_id}: command {command} failed")
        return False


def arm(gcs: Gcs, sys_id: int) -> bool:
    return gcs.command(sys_id, mavlink.MAV_CMD_COMPONENT_ARM_DISARM, [1, 0, 0, 0, 0, 0, 0])


def takeoff(gcs: Gcs, sys_id: int) -> bool:
    # NaN altitude/position: PX4 uses MIS_TAKEOFF_ALT above the current position.
    return gcs.command(sys_id, mavlink.MAV_CMD_NAV_TAKEOFF, [NAN] * 7)


def land(gcs: Gcs, sys_id: int) -> bool:
    return gcs.command(sys_id, mavlink.MAV_CMD_NAV_LAND, [NAN] * 7)


def fly(gcs: Gcs, n: int, *, hover: float, discover_timeout: float) -> int:
    ids = gcs.discover(n, discover_timeout)
    if len(ids) < n:
        gcs.log(
            f"only {len(ids)} of {n} drones found: is PX4 SITL running and the sensor proxy up?"
        )
        return 1
    airborne = [i for i in ids if arm(gcs, i) and takeoff(gcs, i)]
    gcs.log(f"airborne: {airborne}; hovering {hover:.0f} s")
    gcs.poll(hover)
    landed = [i for i in airborne if land(gcs, i)]
    gcs.poll(min(hover, 10.0))  # keep heartbeats going while they descend
    gcs.log(f"landing: {landed}")
    return 0 if len(airborne) == len(landed) == n else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--listen", default="127.0.0.1:14550", help="host:port the GCS listens on")
    ap.add_argument("--drones", type=int, default=3)
    ap.add_argument("--hover", type=float, default=20.0, help="seconds to hover before landing")
    ap.add_argument("--discover-timeout", type=float, default=30.0)
    args = ap.parse_args(argv)
    host, port = args.listen.rsplit(":", 1)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((host, int(port)))
    try:
        return fly(Gcs(sock), args.drones, hover=args.hover, discover_timeout=args.discover_timeout)
    except KeyboardInterrupt:
        return 130
    finally:
        sock.close()


if __name__ == "__main__":
    sys.exit(main())
