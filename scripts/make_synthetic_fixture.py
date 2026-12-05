#!/usr/bin/env python3
"""Generate a SYNTHETIC normal-flight fixture (3 drones) until a real SITL recording exists.

Each drone flies a 50 m circle at 5 m/s; telemetry rates resemble PX4 (HEARTBEAT 1 Hz, ATTITUDE
10 Hz, GLOBAL_POSITION_INT and GPS_RAW_INT 5 Hz, VFR_HUD 4 Hz, SYS_STATUS and BATTERY_STATUS 1 Hz).
The GCS (sys 255, comp 190) sends a 1 Hz HEARTBEAT and one COMMAND_LONG request per drone (a hard
negative). Frames are encoded with pymavlink and decoded by the sensor's own Decoder, so lines have
exactly the format scripts/record_fixture.py produces from Redis:
{"id": "<stream id>", "msg": {<mav:messages entry>}}.

Usage:
    python scripts/make_synthetic_fixture.py [--seconds 20] \
        [--out fixtures/synthetic_normal_3drones.jsonl]
"""

from __future__ import annotations

import argparse
import json
import math
import random
from pathlib import Path

from pymavlink.dialects.v20 import common as mavlink

from dronenet_common import Direction
from sensor.decode import Decoder, RawPacket

T0 = 1_764_756_000.0  # 2025-12-03T10:00:00Z
GCS = ("127.0.0.1", 14550)
CENTERS = [(47.3977, 8.5456), (47.3990, 8.5470), (47.3965, 8.5440)]  # near PX4's default home
RADIUS_M, SPEED_MS, ALT_M = 50.0, 5.0, 20.0
EARTH_R = 6_371_008.8


def drone_state(drone: int, t: float) -> dict[str, float]:
    lat0, lon0 = CENTERS[drone - 1]
    w = SPEED_MS / RADIUS_M
    north, east = RADIUS_M * math.sin(w * t), RADIUS_M * math.cos(w * t)
    vn, ve = RADIUS_M * w * math.cos(w * t), -RADIUS_M * w * math.sin(w * t)
    lat = lat0 + math.degrees(north / EARTH_R)
    lon = lon0 + math.degrees(east / (EARTH_R * math.cos(math.radians(lat0))))
    return {"lat": lat, "lon": lon, "vn": vn, "ve": ve, "yaw": math.atan2(ve, vn)}


def generate(seconds: float, seed: int = 7) -> list[tuple[float, RawPacket]]:
    rng = random.Random(seed)  # noqa: S311 — reproducible test data, not crypto
    packets: list[tuple[float, RawPacket]] = []
    for drone in (1, 2, 3):
        enc = mavlink.MAVLink(None, srcSystem=drone, srcComponent=1)
        gcs = mavlink.MAVLink(None, srcSystem=255, srcComponent=190)
        drone_ep = ("127.0.0.1", 14580 + drone - 1)
        schedule = [
            (1.0, "hb"),
            (0.1, "att"),
            (0.2, "gpos"),
            (0.2, "gps"),
            (0.25, "hud"),
            (1.0, "sys"),
        ]
        schedule += [(1.0, "bat")]
        events: list[tuple[float, str]] = []
        for period, kind in schedule:
            k = 0
            while k * period < seconds:
                events.append((k * period + rng.uniform(0, 0.004) + drone * 0.001, kind))
                k += 1
        events += [(k + 0.5 + rng.uniform(0, 0.004), "gcs_hb") for k in range(int(seconds))]
        events.append((5.0 + drone * 0.1, "gcs_cmd"))
        for t, kind in sorted(events):
            s = drone_state(drone, t)
            tb = int(t * 1000) + 10_000
            if kind == "hb":
                m = enc.heartbeat_encode(2, 12, 157, 50593792, 4)
            elif kind == "att":
                m = enc.attitude_encode(tb, 0.01, -0.02, s["yaw"], 0.0, 0.0, SPEED_MS / RADIUS_M)
            elif kind == "gpos":
                m = enc.global_position_int_encode(
                    tb,
                    round(s["lat"] * 1e7),
                    round(s["lon"] * 1e7),
                    int((488 + ALT_M) * 1000),
                    int(ALT_M * 1000),
                    round(s["vn"] * 100),
                    round(s["ve"] * 100),
                    0,
                    int(math.degrees(s["yaw"]) % 360 * 100),
                )
            elif kind == "gps":
                m = enc.gps_raw_int_encode(
                    tb * 1000,
                    3,
                    round(s["lat"] * 1e7),
                    round(s["lon"] * 1e7),
                    int((488 + ALT_M) * 1000),
                    80,
                    120,
                    int(SPEED_MS * 100),
                    int(math.degrees(s["yaw"]) % 360 * 100),
                    12,
                )
            elif kind == "hud":
                m = enc.vfr_hud_encode(
                    SPEED_MS, SPEED_MS, int(math.degrees(s["yaw"]) % 360), 45, ALT_M, 0.0
                )
            elif kind == "sys":
                m = enc.sys_status_encode(
                    0, 0, 0, 300, 15800 - int(t * 2), 1200, 80 - int(t / 30), 0, 0, 0, 0, 0, 0
                )
            elif kind == "bat":
                m = enc.battery_status_encode(
                    0, 1, 1, 2500, [3950 - int(t)] * 4 + [65535] * 6, 1200, -1, -1, 80 - int(t / 30)
                )
            elif kind == "gcs_hb":
                m = gcs.heartbeat_encode(6, 8, 192, 0, 4)
            else:  # gcs_cmd: MAV_CMD_REQUEST_MESSAGE (512) for AUTOPILOT_VERSION (148)
                m = gcs.command_long_encode(drone, 1, 512, 0, 148, 0, 0, 0, 0, 0, 0)
            sender = gcs if kind.startswith("gcs") else enc
            frame = bytes(m.pack(sender))
            sender.seq = (sender.seq + 1) % 256  # pack() does not advance seq (only send() does)
            if kind.startswith("gcs"):
                pkt = RawPacket(frame, T0 + t, 0.0, drone, GCS, drone_ep, Direction.GCS_TO_DRONE)
            else:
                pkt = RawPacket(frame, T0 + t, 0.0, drone, drone_ep, GCS, Direction.DRONE_TO_GCS)
            packets.append((T0 + t, pkt))
    packets.sort(key=lambda p: p[0])
    return packets


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seconds", type=float, default=20.0)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="fixtures/synthetic_normal_3drones.jsonl")
    args = ap.parse_args()
    decoder = Decoder(include_raw_hex=True)
    last_ms, seq_in_ms, lines = -1, 0, 0
    with Path(args.out).open("w", encoding="utf-8") as fh:
        for ts, pkt in generate(args.seconds, args.seed):
            ms = int(ts * 1000)
            seq_in_ms = seq_in_ms + 1 if ms == last_ms else 0
            last_ms = ms
            for msg in decoder.decode(pkt):
                fh.write(json.dumps({"id": f"{ms}-{seq_in_ms}", "msg": msg.to_json_dict()}) + "\n")
                lines += 1
    print(f"wrote {lines} messages to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
