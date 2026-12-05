#!/usr/bin/env python3
"""Generate a SYNTHETIC labelled dataset: PX4-like flight + the Phase 3b attack matrix (ADR-0004).

Real data comes from PX4 SITL with the sensor proxy running while ``python -m attacks dataset``
plays the matrix, then ``python -m ml build-dataset --redis-url ...``. Where there is no PX4 (cloud
container, CI) this script stands in for PX4 + QGroundControl + the proxy:

* every drone streams PX4-like telemetry (HEARTBEAT 1 Hz, ATTITUDE 10 Hz, GLOBAL_POSITION_INT and
  GPS_RAW_INT 5 Hz, VFR_HUD 4 Hz, SYS_STATUS and BATTERY_STATUS 1 Hz) from a physically consistent
  flight (a circle or a hover: position, velocity and heading agree) with its own boot clock;
* the drone answers what reaches it: COMMAND_ACK for COMMAND_LONG/INT, PARAM_VALUE for PARAM_SET and
  PARAM_REQUEST_READ, a parameter stream for PARAM_REQUEST_LIST (every new request restarts it, so a
  request flood keeps the stream running), MISSION_REQUEST_INT / MISSION_ACK during mission uploads;
* the GCS (sys 255, comp 190, UDP 14550) sends a 1 Hz HEARTBEAT plus benign *hard negatives*:
  parameter downloads, mission uploads, mode/arm/message-interval commands, PARAM_SET of
  safety-critical parameters, and GCS restarts (silence, then the sequence number restarts at 0);
* a passive monitoring tool sometimes joins: its own sys_id from an unregistered endpoint, read-only
  (HEARTBEAT, PARAM_REQUEST_READ), never commands;
* attack runs overlay the exact packets of ``attacks.dataset.build_scenarios`` (same generators and
  seeds as the live runner) on that traffic and write the matching ``mav:labels`` entries;
* after them, ``--hard-sessions N`` training-only sessions per hard-case family (ADR-0018):
  continuous-session spoofing, replay variants, replays of frames really sent in the session,
  manoeuvring normal flight, and busy-GCS normal traffic (mission uploads, commands, restarts).
  The manifest marks them ``train_only``; the split never tests on them, and every original
  session stays byte-identical.

Every datagram is decoded by the sensor's own Decoder, so message lines are what
``scripts/record_fixture.py`` records from Redis. Output (``--out DIR``):
``messages.jsonl.gz`` (``{"id", "msg"}`` per line), ``labels.jsonl`` (``{"id", "label"}`` per line)
and ``manifest.json`` (parameters, sessions, sha256 of both files, ``"synthetic": true``).
The output is byte-for-byte deterministic for the same arguments.

Usage:
    python scripts/make_labelled_dataset.py --out data/synth   # 120 runs + 84 normal + 48 hard
    python scripts/make_labelled_dataset.py --mini --out fixtures/synth_mini # small test fixture
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import random
import re
import uuid
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from pymavlink.dialects.v20 import common as mavlink

from attacks.config import AttackConfig, Role
from attacks.dataset import build_scenarios, dataset_hash
from attacks.frames import Encoder, schedule
from attacks.generators import generate, resolve_phase
from attacks.scenarios import AttackerSpec, PhaseSpec
from dronenet_common import AttackType, Direction, Label, LabelPhase, streams
from sensor.decode import Decoder, RawPacket

# 2: training-only hard-case sessions (ADR-0018); 3: + gcs_busy hard negatives. Originals unchanged.
GENERATOR_VERSION = 3
T0 = 1_764_756_000.0  # 2025-12-03T10:00:00Z
NS = uuid.UUID("6f1d6b0e-6a8e-4f7e-9a51-3d5c2b7e0c11")  # uuid5 namespace: deterministic IDs
HOST = "127.0.0.1"
GCS_SYS, GCS_COMP, GCS_PORT = 255, 190, 14550
DRONE_BASE_PORT = 14580
HOME = (47.3977, 8.5456)  # PX4 SITL default home
EARTH_R = 6_371_008.8
SAFETY_PARAMS = ("NAV_RCL_ACT", "GF_ACTION", "COM_LOW_BAT_ACT", "NAV_DLL_ACT")
OTHER_PARAMS = (
    "MPC_XY_VEL_MAX",
    "MPC_Z_VEL_MAX_UP",
    "MIS_TAKEOFF_ALT",
    "RTL_RETURN_ALT",
)
# PX4 custom_mode values (main_mode << 16 | sub_mode << 24): POSCTL, AUTO.LOITER, AUTO.MISSION, RTL.
PX4_MODES = (
    3 << 16,
    (4 << 16) | (3 << 24),
    (4 << 16) | (4 << 24),
    (4 << 16) | (5 << 24),
)
SCENARIO_ID = re.compile(r"^ds-(?P<type>[a-z_]+)-(?P<pset>\d+)-(?P<seed>\d+)$")

BuildFn = Callable[[mavlink.MAVLink], mavlink.MAVLink_message]


@dataclass(frozen=True)
class Datagram:
    """One UDP datagram reaching the proxy on drone ``drone``'s link."""

    t: float
    drone: int
    to_drone: bool  # True: arrives on the proxy GCS side (gcs_to_drone)
    src: tuple[str, int]
    data: bytes


@dataclass
class Options:
    drones: int = 3
    seeds: list[int] = field(default_factory=lambda: [1, 2, 3])
    param_sets: list[int] | None = None  # None: all three
    normal_sessions: int = 24
    normal_s: float = 120.0
    prelude_s: float = 5.0
    attack_s: float = 10.0
    tail_s: float = 5.0
    gap_s: float = 30.0
    n_params: int = 900
    param_rate_hz: float = 250.0
    p_param_download: float = 0.3
    p_mission_upload: float = 0.3
    p_commands: float = 0.5
    p_param_set: float = 0.25
    p_gcs_restart: float = 0.2
    p_monitor: float = 0.3
    # ADR-0018: sessions per hard-case family, training only (0 = the original matrix only)
    hard_sessions: int = 0


def rng_for(*parts: object) -> random.Random:
    return random.Random(":".join(str(p) for p in parts))  # noqa: S311 - reproducible data


# ── drone flight + telemetry ───────────────────────────────────────────────────────────────────
class Flight:
    """A physically consistent trajectory: a circle at constant speed, or a hover."""

    def __init__(self, drone: int, rng: random.Random) -> None:
        self.lat0 = HOME[0] + 0.0009 * (drone - 1)  # drones ~100 m apart
        self.lon0 = HOME[1] + 0.0012 * ((drone - 1) % 2)
        self.hover = rng.random() < 0.2
        self.radius = rng.uniform(15.0, 80.0)
        self.speed = 0.0 if self.hover else rng.uniform(2.0, 10.0)
        self.direction = rng.choice((1.0, -1.0))
        self.alt = rng.uniform(10.0, 60.0)
        self.phase0 = rng.uniform(0.0, 2 * math.pi)
        self.boot_s = rng.uniform(60.0, 900.0)  # seconds since boot when the session starts
        self.battery0 = rng.uniform(55.0, 100.0)
        self.mode = rng.choice(PX4_MODES)

    def state(self, t: float) -> dict[str, float]:
        w = self.direction * self.speed / self.radius
        a = self.phase0 + w * t
        north, east = self.radius * math.sin(a), self.radius * math.cos(a)
        vn, ve = self.radius * w * math.cos(a), -self.radius * w * math.sin(a)
        lat = self.lat0 + math.degrees(north / EARTH_R)
        lon = self.lon0 + math.degrees(east / (EARTH_R * math.cos(math.radians(self.lat0))))
        yaw = math.atan2(ve, vn) if self.speed > 0 else self.phase0
        return {"lat": lat, "lon": lon, "vn": vn, "ve": ve, "yaw": yaw, "alt": self.alt}

    def tb_ms(self, t: float) -> int:
        return int((self.boot_s + t) * 1000)

    # What telemetry reports besides position. A circle at constant speed: small attitude wobble
    # without reported rates, no climb, a slow linear battery drain.
    def attitude(self, t: float) -> tuple[float, float, float, float, float]:
        """(roll, pitch, rollspeed, pitchspeed, yawspeed)."""
        return 0.02 * math.sin(3 * t), 0.02 * math.cos(2 * t), 0.0, 0.0, 0.0

    def climb(self, t: float) -> float:
        return 0.0

    def throttle(self, t: float, groundspeed: float) -> int:
        return 45 + int(groundspeed * 2)

    def battery(self, t: float) -> tuple[int, int, int]:
        """(remaining %, pack mV for SYS_STATUS, cell mV for BATTERY_STATUS)."""
        pct = max(5, int(self.battery0 - 0.02 * t))
        return pct, 11_000 + pct * 16, 3_700 + pct * 5


class ManoeuvreFlight(Flight):
    """Phase 9-2 hard negative (ADR-0018): a flight that accelerates, turns and climbs.

    Segments of 4-20 s each pick a target speed (0-15 m/s), turn rate and climb rate; acceleration
    is limited (3 m/s^2) and smoothed, so the vehicle is physically plausible. Everything it reports
    is derived from one integrated state: position from velocity, attitude from acceleration (pitch
    from the along-track part, roll from the centripetal part) with the matching body rates, and
    battery sag from the throttle. GPS, physics and baseline signals stay inside real limits, while
    speed, acceleration, attitude and voltage vary far more than the steady circle's.
    """

    DT = 0.02

    def __init__(self, drone: int, rng: random.Random, duration: float) -> None:
        super().__init__(drone, rng)
        n = int((duration + 2.0) / self.DT) + 2
        v, psi, h, a_f, r_f = rng.uniform(0.0, 8.0), rng.uniform(0, 2 * math.pi), self.alt, 0.0, 0.0
        north = east = used = 0.0
        self._s: list[tuple[float, ...]] = []
        seg_end, target_v, turn, climb = 0.0, v, 0.0, 0.0
        for i in range(n):
            t = i * self.DT
            if t >= seg_end:
                seg_end = t + rng.uniform(4.0, 20.0)
                target_v = rng.choice((0.0, rng.uniform(2.0, 15.0), rng.uniform(5.0, 15.0)))
                turn = rng.choice((0.0, rng.uniform(-0.35, 0.35)))
                climb = rng.choice((0.0, 0.0, rng.uniform(-2.0, 2.0)))
            if (h <= 8.0 and climb < 0) or (h >= 120.0 and climb > 0):
                climb = 0.0
            a_cmd = max(-3.0, min(3.0, (target_v - v) / 1.5))
            a_f += (a_cmd - a_f) * min(1.0, self.DT / 0.5)  # smoothed: no attitude steps
            v = max(0.0, v + a_f * self.DT)
            r_f += ((turn if v > 0.5 else 0.0) - r_f) * min(1.0, self.DT / 1.0)  # roll in gently
            r = r_f
            pitch = -math.atan2(a_f, 9.81)
            roll = math.atan2(v * r, 9.81)
            thr = min(100.0, max(20.0, 40 + 3 * v + 8 * climb + 6 * abs(a_f)))
            used += thr / 50.0 * 0.02 * self.DT  # % of capacity, ~0.02 %/s at cruise
            self._s.append((north, east, h, v, psi, r, climb, roll, pitch, thr, used))
            north += v * math.cos(psi) * self.DT
            east += v * math.sin(psi) * self.DT
            psi += r * self.DT
            h += climb * self.DT

    def _at(self, t: float) -> tuple[float, ...]:
        i = min(len(self._s) - 2, max(0, int(t / self.DT)))
        a, b = self._s[i], self._s[i + 1]
        w = min(1.0, max(0.0, t / self.DT - i))
        return tuple(x + (y - x) * w for x, y in zip(a, b, strict=True))

    def state(self, t: float) -> dict[str, float]:
        north, east, h, v, psi, *_ = self._at(t)
        lat = self.lat0 + math.degrees(north / EARTH_R)
        lon = self.lon0 + math.degrees(east / (EARTH_R * math.cos(math.radians(self.lat0))))
        return {
            "lat": lat,
            "lon": lon,
            "vn": v * math.cos(psi),
            "ve": v * math.sin(psi),
            "yaw": math.atan2(math.sin(psi), math.cos(psi)),
            "alt": h,
        }

    def attitude(self, t: float) -> tuple[float, float, float, float, float]:
        *_, r, _climb, roll, pitch, _thr, _used = self._at(t)
        d = 0.05  # rates are the derivative of the reported angles (what a gyro would measure)
        roll2, pitch2 = self._at(t + d)[7:9]
        return roll, pitch, (roll2 - roll) / d, (pitch2 - pitch) / d, r

    def climb(self, t: float) -> float:
        return self._at(t)[6]

    def throttle(self, t: float, groundspeed: float) -> int:
        return int(self._at(t)[9])

    def battery(self, t: float) -> tuple[int, int, int]:
        thr, used = self._at(t)[9:11]
        pct = max(5, int(self.battery0 - used))
        sag = int(6 * thr)  # mV of load sag; changes no faster than the throttle allows
        return pct, 11_000 + pct * 16 - sag, 3_700 + pct * 5 - sag // 4


def telemetry(f: Flight, duration: float, rng: random.Random) -> list[tuple[float, BuildFn]]:
    """PX4-like telemetry specs (relative time, encoder call) for one drone."""
    out: list[tuple[float, BuildFn]] = []

    def hb(t: float) -> BuildFn:
        return lambda m: m.heartbeat_encode(2, 12, 81 + 128, f.mode, 4)

    def att(t: float) -> BuildFn:
        s = f.state(t)
        roll, pitch, rs, ps, ys = f.attitude(t)
        return lambda m: m.attitude_encode(f.tb_ms(t), roll, pitch, s["yaw"], rs, ps, ys)

    def gpi(t: float) -> BuildFn:
        s = f.state(t)
        hdg = int(math.degrees(s["yaw"]) * 100) % 36000
        return lambda m: m.global_position_int_encode(
            f.tb_ms(t),
            int(s["lat"] * 1e7),
            int(s["lon"] * 1e7),
            int((488.0 + s["alt"]) * 1000),
            int(s["alt"] * 1000),
            int(s["vn"] * 100),
            int(s["ve"] * 100),
            int(-f.climb(t) * 100),  # vz: down is positive
            hdg,
        )

    def gps(t: float) -> BuildFn:
        s = f.state(t)
        noise = (rng.gauss(0, 0.5) / EARTH_R, rng.gauss(0, 0.5) / EARTH_R)
        vel = int(math.hypot(s["vn"], s["ve"]) * 100)
        cog = int(math.degrees(s["yaw"]) * 100) % 36000
        lat, lon = s["lat"] + math.degrees(noise[0]), s["lon"] + math.degrees(noise[1])
        usec = int((f.boot_s + t) * 1e6)
        return lambda m: m.gps_raw_int_encode(
            usec,
            3,
            int(lat * 1e7),
            int(lon * 1e7),
            int((488 + s["alt"]) * 1000),
            90,
            130,
            vel,
            cog,
            14,
        )

    def vfr(t: float) -> BuildFn:
        s = f.state(t)
        gs = math.hypot(s["vn"], s["ve"])
        hdg = int(math.degrees(s["yaw"])) % 360
        thr, climb = f.throttle(t, gs), f.climb(t)
        return lambda m: m.vfr_hud_encode(gs, gs, hdg, thr, s["alt"], climb)

    def sys_status(t: float) -> BuildFn:
        pct, mv, _cell = f.battery(t)
        return lambda m: m.sys_status_encode(0, 0, 0, 250, mv, 1400, pct, 0, 0, 0, 0, 0, 0)

    def battery(t: float) -> BuildFn:
        pct, _mv, cell = f.battery(t)
        cells = [cell] * 4 + [65535] * 6
        return lambda m: m.battery_status_encode(0, 0, 0, 2500, cells, 1400, -1, -1, pct)

    for rate, fn in ((1.0, hb), (10.0, att), (5.0, gpi), (5.0, gps), (4.0, vfr)):
        out.extend((t, fn(t)) for t in schedule(rate, duration, rng, jitter=0.03))
    out.extend((t, sys_status(t)) for t in schedule(1.0, duration, rng, jitter=0.03))
    out.extend((t, battery(t)) for t in schedule(1.0, duration, rng, jitter=0.03))
    return out


# ── how the drone answers what reaches it ──────────────────────────────────────────────────────
def responses(
    incoming: list[Datagram], drone: int, base: float, opts: Options, rng: random.Random
) -> list[tuple[float, BuildFn]]:
    """PX4's replies to GCS-side datagrams on this drone's link (relative times)."""
    parser = mavlink.MAVLink(None)
    parser.robust_parsing = True
    out: list[tuple[float, BuildFn]] = []
    list_requests: list[float] = []
    mission_count = 0
    for d in incoming:
        msgs = parser.parse_buffer(d.data) or []
        for msg in msgs:
            t = d.t - base
            target = getattr(msg, "target_system", drone)
            if target not in (0, drone):
                continue
            sender = (msg.get_srcSystem(), msg.get_srcComponent())
            delay = rng.uniform(0.004, 0.03)
            kind = msg.get_type()
            if kind in ("COMMAND_LONG", "COMMAND_INT"):
                cmd = int(msg.command)
                out.append(
                    (
                        t + delay,
                        lambda m, c=cmd, s=sender: m.command_ack_encode(c, 0, 0, 0, *s),
                    )
                )
            elif kind == "PARAM_SET":
                pid, val, ptype = (
                    msg.param_id,
                    float(msg.param_value),
                    int(msg.param_type),
                )
                out.append(
                    (
                        t + delay,
                        lambda m, p=pid, v=val, ty=ptype: m.param_value_encode(
                            p.encode()[:16], v, ty, opts.n_params, 65535
                        ),
                    )
                )
            elif kind == "PARAM_REQUEST_READ":
                pid = msg.param_id or f"P{int(msg.param_index):04d}"
                out.append(
                    (
                        t + delay,
                        lambda m, p=pid: m.param_value_encode(
                            p.encode()[:16], 1.0, 9, opts.n_params, 65535
                        ),
                    )
                )
            elif kind == "PARAM_REQUEST_LIST":
                list_requests.append(t)
            elif kind == "MISSION_COUNT":
                mission_count = int(msg.count)
                out.append(
                    (
                        t + delay,
                        lambda m, s=sender: m.mission_request_int_encode(*s, 0, 0),
                    )
                )
            elif kind == "MISSION_ITEM_INT":
                nxt = int(msg.seq) + 1
                if nxt < mission_count:
                    out.append(
                        (
                            t + delay,
                            lambda m, s=sender, n=nxt: m.mission_request_int_encode(*s, n, 0),
                        )
                    )
                else:
                    out.append((t + delay, lambda m, s=sender: m.mission_ack_encode(*s, 0, 0)))
    # Parameter stream: each PARAM_REQUEST_LIST restarts it from index 0.
    list_requests.sort()
    for i, r in enumerate(list_requests):
        stop = list_requests[i + 1] if i + 1 < len(list_requests) else math.inf
        for k in range(opts.n_params):
            tk = r + 0.01 + k / opts.param_rate_hz
            if tk >= stop:
                break
            out.append(
                (
                    tk,
                    lambda m, k=k: m.param_value_encode(
                        f"P{k:04d}".encode(), float(k % 7), 9, opts.n_params, k
                    ),
                )
            )
    return out


def drone_datagrams(
    drone: int,
    base: float,
    duration: float,
    incoming: list[Datagram],
    opts: Options,
    rng: random.Random,
    manoeuvre: bool = False,
) -> list[Datagram]:
    """All frames the drone itself sends (telemetry + replies), one encoder so seq is continuous."""
    flight = ManoeuvreFlight(drone, rng, duration) if manoeuvre else Flight(drone, rng)
    specs = telemetry(flight, duration, rng) + responses(incoming, drone, base, opts, rng)
    specs.sort(key=lambda s: s[0])
    enc = Encoder(drone, 1)
    src = (HOST, DRONE_BASE_PORT + drone - 1)
    return [
        Datagram(base + t, drone, False, src, enc.frame(build(enc.encoder)))
        for t, build in specs
        if t < duration + 1.0  # a reply may trail the session slightly
    ]


# ── the GCS and other benign endpoints ─────────────────────────────────────────────────────────
def gcs_datagrams(
    base: float, duration: float, opts: Options, rng: random.Random
) -> tuple[list[Datagram], list[str]]:
    """Benign GCS traffic on every link, plus the episodes that make it non-trivial."""
    out: list[Datagram] = []
    episodes: list[str] = []
    src = (HOST, GCS_PORT)
    restart: tuple[float, float] | None = None
    if duration >= 8 and rng.random() < opts.p_gcs_restart:
        t_r = rng.uniform(2.0, duration - 5.0)
        restart = (t_r, t_r + rng.uniform(2.0, 4.0))
        episodes.append(f"gcs_restart@{t_r:.1f}s")

    for drone in range(1, opts.drones + 1):
        encs = [
            Encoder(GCS_SYS, GCS_COMP),
            Encoder(GCS_SYS, GCS_COMP),
        ]  # before/after a restart

        def send(t: float, build: BuildFn, drone: int = drone, encs: list[Encoder] = encs) -> None:
            if restart and restart[0] <= t < restart[1]:
                return  # GCS process is down
            enc = encs[1] if restart and t >= restart[1] else encs[0]
            out.append(Datagram(base + t, drone, True, src, enc.frame(build(enc.encoder))))

        for t in schedule(1.0, duration, rng, jitter=0.05):
            send(t, lambda m: m.heartbeat_encode(6, 8, 0, 0, 4))
        if restart and rng.random() < 0.5:  # a restarted GCS re-reads the parameters
            send(restart[1] + 0.2, lambda m, d=drone: m.param_request_list_encode(d, 1))
            episodes.append(f"param_download(d{drone},after_restart)")
        if duration < 4:
            continue
        if rng.random() < opts.p_param_download:
            t = rng.uniform(0.5, duration - 3.0)
            send(t, lambda m, d=drone: m.param_request_list_encode(d, 1))
            episodes.append(f"param_download(d{drone})@{t:.1f}s")
        if rng.random() < opts.p_mission_upload:
            t0, n = rng.uniform(0.5, duration - 3.0), rng.randint(4, 16)
            send(t0, lambda m, d=drone, n=n: m.mission_count_encode(d, 1, n))
            f = Flight(drone, rng_for("mission", base, drone))
            for k in range(n):
                tk = t0 + (k + 1) * rng.uniform(0.03, 0.08)
                lat = int((f.lat0 + 0.0002 * k) * 1e7)
                lon = int(f.lon0 * 1e7)
                send(
                    tk,
                    lambda m, d=drone, k=k, la=lat, lo=lon: m.mission_item_int_encode(
                        d, 1, k, 3, 16, 1 if k == 0 else 0, 1, 0, 0, 0, 0, la, lo, 30.0
                    ),
                )
            episodes.append(f"mission_upload(d{drone},n={n})@{t0:.1f}s")
        if rng.random() < opts.p_commands:
            for _ in range(rng.randint(1, 3)):
                t = rng.uniform(0.5, duration - 1.0)
                choice = rng.randrange(5)
                if choice == 0:
                    mode = rng.choice(PX4_MODES)
                    send(t, lambda m, d=drone, md=mode: m.set_mode_encode(d, 1, md))
                elif choice == 1:  # MAV_CMD_DO_SET_MODE
                    send(
                        t,
                        lambda m, d=drone: m.command_long_encode(d, 1, 176, 0, 1, 4, 0, 0, 0, 0, 0),
                    )
                elif choice == 2:  # MAV_CMD_COMPONENT_ARM_DISARM (arm, no force)
                    send(
                        t,
                        lambda m, d=drone: m.command_long_encode(d, 1, 400, 0, 1, 0, 0, 0, 0, 0, 0),
                    )
                elif choice == 3:  # MAV_CMD_SET_MESSAGE_INTERVAL
                    send(
                        t,
                        lambda m, d=drone: m.command_long_encode(
                            d, 1, 511, 0, 33, 100000, 0, 0, 0, 0, 0
                        ),
                    )
                else:  # MAV_CMD_REQUEST_MESSAGE
                    send(
                        t,
                        lambda m, d=drone: m.command_long_encode(
                            d, 1, 512, 0, 148, 0, 0, 0, 0, 0, 0
                        ),
                    )
            episodes.append(f"commands(d{drone})")
        if rng.random() < opts.p_param_set:
            t = rng.uniform(0.5, duration - 1.0)
            pid = rng.choice(SAFETY_PARAMS if rng.random() < 0.6 else OTHER_PARAMS)
            val = float(rng.choice((0, 1, 2, 3)))
            send(
                t,
                lambda m, d=drone, p=pid, v=val: m.param_set_encode(d, 1, p.encode(), v, 6),
            )
            episodes.append(f"param_set(d{drone},{pid})@{t:.1f}s")

    if duration >= 8 and rng.random() < opts.p_monitor:
        sys_id = rng.choice((254, 250, 245, 200))
        port = rng.randint(40_000, 60_000)
        a = rng.uniform(0.0, duration - 5.0)
        b = min(duration, a + rng.uniform(5.0, 60.0))
        links = rng.sample(range(1, opts.drones + 1), rng.randint(1, opts.drones))
        for drone in links:
            enc = Encoder(sys_id, GCS_COMP)
            for t in schedule(1.0, b - a, rng, jitter=0.05):
                data = enc.frame(enc.encoder.heartbeat_encode(6, 8, 0, 0, 4))
                out.append(Datagram(base + a + t, drone, True, (HOST, port), data))
            for _ in range(rng.randint(0, 3)):
                t = rng.uniform(a, b)
                idx = rng.randrange(opts.n_params)
                read = enc.encoder.param_request_read_encode(drone, 1, b"", idx)
                out.append(Datagram(base + t, drone, True, (HOST, port), enc.frame(read)))
        episodes.append(f"monitor(sys={sys_id},port={port},links={sorted(links)})@{a:.1f}s")
    return out, episodes


# ── sessions ───────────────────────────────────────────────────────────────────────────────────
@dataclass
class Session:
    kind: str  # "normal" | "attack"
    base: float
    duration: float
    seed: int
    scenario_id: str | None = None
    attack_type: str | None = None
    param_set: int | None = None
    target: int | None = None
    attacker: dict[str, Any] | None = None
    episodes: list[str] = field(default_factory=list)
    # ADR-0018: hard-case sessions (appended after the original matrix) are for training only;
    # the split never puts them in the test set.
    train_only: bool = False
    hard_case: str | None = None
    manoeuvre: bool = False


def simulate(session: Session, attack: list[Datagram], opts: Options) -> list[Datagram]:
    rng = rng_for("session", session.kind, session.scenario_id or session.base, session.seed)
    gcs, session.episodes = gcs_datagrams(session.base, session.duration, opts, rng)
    to_drone = sorted(gcs + [d for d in attack if d.to_drone], key=lambda d: d.t)
    out = list(gcs) + list(attack)
    for drone in range(1, opts.drones + 1):
        incoming = [d for d in to_drone if d.drone == drone]
        out.extend(
            drone_datagrams(
                drone, session.base, session.duration, incoming, opts, rng, session.manoeuvre
            )
        )
    out.sort(key=lambda d: (d.t, d.drone, d.src))
    return out


def label(
    run_id: uuid.UUID,
    scenario_id: str,
    idx: int,
    phase: LabelPhase,
    ts: float,
    eff: Any,
) -> Label:
    return Label.model_validate(
        {
            "schema_version": 1,
            "label_id": str(uuid.uuid5(NS, f"{scenario_id}:{idx}:{phase.value}")),
            "scenario_id": scenario_id,
            "run_id": str(run_id),
            "attack_type": eff.attack_type.value,
            "phase": phase.value,
            "ts": ts,
            "target_sys_id": eff.target_sys_id,
            "attacker": eff.label_attacker(),
            "params": eff.label_params(),
        }
    )


class StreamIds:
    """Monotonic Redis-style stream IDs (<ms>-<seq>) from capture times."""

    def __init__(self) -> None:
        self.ms, self.seq = -1, 0

    def next(self, ts: float) -> str:
        ms = int(ts * 1000)
        if ms > self.ms:
            self.ms, self.seq = ms, 0
        else:
            self.seq += 1
        return f"{self.ms}-{self.seq}"


# ── training-only hard cases (Phase 9-2, ADR-0018) ─────────────────────────────────────────────
HARD_FAMILIES = (
    "spoof_continuous",
    "replay_variant",
    "replay_session_frames",
    "manoeuvre",
    "gcs_busy",  # appended last: the other families keep their ports
)
# gcs_busy: a normal session in which the real GCS uploads missions, sends commands and restarts -
# the legitimate counterpart of replay_session_frames' re-sent GCS commands (hard negatives).
GCS_BUSY = {"p_mission_upload": 1.0, "p_commands": 1.0, "p_gcs_restart": 0.5, "p_param_set": 0.5}
COMMAND_MSGS = frozenset(
    {"COMMAND_LONG", "COMMAND_INT", "SET_MODE", "PARAM_SET", "MISSION_COUNT", "MISSION_ITEM_INT"}
)
TELEMETRY_MSGS = frozenset({"GLOBAL_POSITION_INT", "ATTITUDE", "VFR_HUD", "SYS_STATUS"})


@dataclass(frozen=True)
class LabelSource:
    """What :func:`label` needs from an attack phase, for replays this script builds itself."""

    attack_type: AttackType
    target_sys_id: int
    attacker: dict[str, Any]
    params: dict[str, Any]

    def label_attacker(self) -> dict[str, Any]:
        return self.attacker

    def label_params(self) -> dict[str, Any]:
        return self.params


def _labels(scenario_id: str, start: float, end: float, eff: Any) -> list[Label]:
    run_id = uuid.uuid5(NS, scenario_id)
    return [
        label(run_id, scenario_id, 0, LabelPhase.START, start - 0.001, eff),
        label(run_id, scenario_id, 0, LabelPhase.END, end, eff),
    ]


def _frame_type(parser: Any, data: bytes) -> str:
    msgs = parser.parse_buffer(data) or []
    return msgs[0].get_type() if msgs else ""


def hard_case(
    family: str, k: int, t: float, opts: Options, cfg: AttackConfig
) -> tuple[Session, list[Datagram], list[Label]]:
    """One training-only session of ``family`` starting at ``t`` (deterministic in ``k``).

    - ``spoof_continuous``: a spoofer inside a long, busy session (GCS restarts, downloads,
      monitors), posing as the GCS, as the link's own drone, or as another drone; 1-4 Hz, 20-40 s.
    - ``replay_variant``: the simulator's COMMAND_LONG replay with other counts, speeds and rates.
    - ``replay_session_frames``: frames really sent earlier in the session - the GCS's commands,
      or the drone's own telemetry - re-sent from a foreign endpoint.
    - ``manoeuvre``: normal flight that accelerates, turns and climbs (no attack).
    - ``gcs_busy``: normal traffic in which the real GCS uploads missions, sends commands and
      restarts (no attack): the legitimate twin of a replay of the session's GCS commands.
    """
    r = rng_for("hard", family, k)
    seed = 100 + k
    target = 1 + k % opts.drones
    port = 14800 + HARD_FAMILIES.index(family) * 40 + k % 40
    sid = f"hc-{family.replace('_', '-')}-{k}"
    if family == "manoeuvre":
        session = Session(
            "normal",
            t,
            opts.normal_s,
            seed=1000 + k,
            train_only=True,
            hard_case=family,
            manoeuvre=True,
        )
        return session, simulate(session, [], opts), []
    if family == "gcs_busy":
        session = Session(
            "normal", t, opts.normal_s, seed=2000 + k, train_only=True, hard_case=family
        )
        return session, simulate(session, [], replace(opts, **GCS_BUSY)), []

    prelude = r.uniform(20.0, 60.0) if family == "spoof_continuous" else r.uniform(10.0, 40.0)
    if family in ("spoof_continuous", "replay_variant"):
        if family == "spoof_continuous":
            mode = k % 3
            other = 1 + (target % opts.drones)
            spoof = (GCS_SYS, target, other)[mode]
            phase = PhaseSpec(
                attack_type=AttackType.SPOOFED_SYSID,
                duration_s=r.uniform(20.0, 40.0),
                target_sys_id=target,
                attacker=AttackerSpec(sys_id=40 + mode, port=port),
                role=Role.AS_DRONE if mode == 1 else Role.AS_GCS,
                rate_hz=(1.0, 2.0, 4.0)[(k // 3) % 3],
                params={"spoof_sys_id": spoof, "source_comp_id": GCS_COMP if mode == 0 else 1},
            )
        else:
            phase = PhaseSpec(
                attack_type=AttackType.REPLAY,
                duration_s=r.uniform(10.0, 20.0),
                target_sys_id=target,
                attacker=AttackerSpec(sys_id=43, port=port),
                rate_hz=(2.0, 5.0, 10.0)[k % 3],
                params={"count": (3, 5, 12)[k % 3], "speedup": (1.0, 3.0, 20.0)[(k // 3) % 3]},
            )
        eff = resolve_phase(phase, cfg, HOST)
        session = Session(
            "attack",
            t,
            prelude + eff.duration_s + opts.tail_s,
            seed=seed,
            scenario_id=sid,
            attack_type=eff.attack_type.value,
            target=target,
            attacker=eff.label_attacker(),
            train_only=True,
            hard_case=family,
            manoeuvre=k % 2 == 1,
        )
        start = t + prelude
        attack = [
            Datagram(start + pk.offset_s, target, pk.role is Role.AS_GCS, (HOST, port), pk.data)
            for pk in generate(eff, rng_for(seed, 0, eff.attack_type.value))
        ]
        return (
            session,
            simulate(session, attack, opts),
            _labels(sid, start, start + eff.duration_s, eff),
        )

    # replay_session_frames: two passes. Pass 1 is the session as it would be; the replay re-sends
    # frames from it, and pass 2 is the same session (same seeds) with the replay overlaid, so the
    # drone also answers replayed commands.
    duration = r.uniform(8.0, 20.0)
    session = Session(
        "attack",
        t,
        prelude + duration + opts.tail_s,
        seed=seed,
        scenario_id=sid,
        attack_type=AttackType.REPLAY.value,
        target=target,
        train_only=True,
        hard_case=family,
    )
    start = t + prelude
    parser = mavlink.MAVLink(None)
    parser.robust_parsing = True
    first = [d for d in simulate(session, [], opts) if d.drone == target and d.t < start - 1.0]
    commands = [
        d
        for d in first
        if d.to_drone and d.src == (HOST, GCS_PORT) and _frame_type(parser, d.data) in COMMAND_MSGS
    ]
    if k % 2 == 0 and commands:
        source, picked, sys_id = "gcs_commands", commands[-r.randint(1, 6) :], GCS_SYS
    else:
        recent = [
            d
            for d in first
            if not d.to_drone
            and d.t >= start - 25.0
            and _frame_type(parser, d.data) in TELEMETRY_MSGS
        ]
        a = r.randrange(max(1, len(recent) - 40))
        source, picked, sys_id = "drone_telemetry", recent[a : a + r.randint(5, 40)], target
    if not picked:
        raise RuntimeError(f"{sid}: nothing to replay before {start:.1f}")
    rate = r.choice((1.0, 2.0, 5.0, 10.0, 25.0))
    attack = [
        Datagram(
            start + off,
            target,
            picked[i % len(picked)].to_drone,
            (HOST, port),
            picked[i % len(picked)].data,
        )
        for i, off in enumerate(schedule(rate, duration, r, jitter=0.1))
    ]
    eff = LabelSource(
        AttackType.REPLAY,
        target,
        {"ip": HOST, "port": port, "sys_id": sys_id},
        {"source": source, "frames": len(picked), "rate_hz": rate},
    )
    session.attacker = eff.attacker
    return session, simulate(session, attack, opts), _labels(sid, start, start + duration, eff)


def build(opts: Options) -> tuple[list[str], list[str], dict[str, Any]]:
    cfg = AttackConfig(drones=opts.drones)
    scenarios = build_scenarios(
        cfg, opts.seeds, normal_prelude_s=opts.prelude_s, attack_s=opts.attack_s
    )
    if opts.param_sets is not None:
        scenarios = [
            s
            for s in scenarios
            if int(SCENARIO_ID.match(s.scenario_id)["pset"]) in opts.param_sets  # type: ignore[index]
        ]
    # Interleave the normal sessions evenly between attack runs.
    order: list[tuple[str, Any]] = [("attack", s) for s in scenarios]
    every = max(1, len(scenarios) // max(opts.normal_sessions, 1))
    for k in range(opts.normal_sessions):
        order.insert(min(len(order), (k + 1) * (every + 1) - 1), ("normal", k))

    decoder = Decoder(include_raw_hex=True)
    msg_ids, label_ids = StreamIds(), StreamIds()
    messages: list[str] = []
    labels: list[str] = []
    sessions: list[Session] = []

    def emit(session: Session, datagrams: list[Datagram], pending_labels: list[Label]) -> None:
        for d in datagrams:
            direction = Direction.GCS_TO_DRONE if d.to_drone else Direction.DRONE_TO_GCS
            dst = (HOST, DRONE_BASE_PORT + d.drone - 1) if d.to_drone else (HOST, GCS_PORT)
            pkt = RawPacket(d.data, d.t, d.t, d.drone, d.src, dst, direction)
            for msg in decoder.decode(pkt):
                data = streams.encode_entry(msg)[streams.DATA_FIELD]
                messages.append(f'{{"id":"{msg_ids.next(msg.ts)}","msg":{data}}}')
        for lbl in pending_labels:
            data = streams.encode_entry(lbl)[streams.DATA_FIELD]
            labels.append(f'{{"id":"{label_ids.next(lbl.ts)}","label":{data}}}')
        sessions.append(session)

    t = T0
    for kind, item in order:
        if kind == "normal":
            session = Session("normal", t, opts.normal_s, seed=item)
            attack: list[Datagram] = []
            pending_labels: list[Label] = []
        else:
            sc = item
            m = SCENARIO_ID.match(sc.scenario_id)
            if m is None:
                raise ValueError(f"unexpected scenario id {sc.scenario_id}")
            phase = sc.phases[0]
            eff = resolve_phase(phase, cfg, HOST)
            session = Session(
                "attack",
                t,
                opts.prelude_s + eff.duration_s + opts.tail_s,
                seed=sc.seed,
                scenario_id=sc.scenario_id,
                attack_type=eff.attack_type.value,
                param_set=int(m["pset"]),
                target=eff.target_sys_id,
                attacker=eff.label_attacker(),
            )
            start = t + opts.prelude_s
            rng = rng_for(sc.seed, 0, eff.attack_type.value)  # same seed recipe as the runner
            attack = [
                Datagram(
                    start + pk.offset_s,
                    eff.target_sys_id,
                    pk.role is Role.AS_GCS,
                    (HOST, eff.attacker_port),
                    pk.data,
                )
                for pk in generate(eff, rng)
            ]
            run_id = uuid.uuid5(NS, sc.scenario_id)
            pending_labels = [
                label(run_id, sc.scenario_id, 0, LabelPhase.START, start - 0.001, eff),
                label(
                    run_id,
                    sc.scenario_id,
                    0,
                    LabelPhase.END,
                    start + eff.duration_s,
                    eff,
                ),
            ]
        emit(session, simulate(session, attack, opts), pending_labels)
        t += session.duration + opts.gap_s

    # ADR-0018: training-only hard cases, after every original session, so the original sessions
    # (and the held-out test runs among them) are byte-identical to a build without them.
    for k in range(opts.hard_sessions):
        for family in HARD_FAMILIES:
            session, datagrams, pending_labels = hard_case(family, k, t, opts, cfg)
            emit(session, datagrams, pending_labels)
            t += session.duration + opts.gap_s

    manifest = {
        "synthetic": True,
        "generator": "scripts/make_labelled_dataset.py",
        "generator_version": GENERATOR_VERSION,
        "options": asdict(opts),
        "scenario_matrix_hash": dataset_hash(scenarios),
        "n_attack_runs": len(scenarios),
        "n_normal_sessions": opts.normal_sessions,
        "n_hard_sessions": sum(s.train_only for s in sessions),
        "n_messages": len(messages),
        "n_labels": len(labels),
        "known_endpoints": [[HOST, GCS_PORT]]
        + [[HOST, DRONE_BASE_PORT + i] for i in range(opts.drones)],
        "known_sys_ids": [*range(1, opts.drones + 1), GCS_SYS],
        "sessions": [asdict(s) for s in sessions],
    }
    return messages, labels, manifest


def write(out: Path, messages: list[str], labels: list[str], manifest: dict[str, Any]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    msg_path = out / "messages.jsonl.gz"
    with msg_path.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz:
        gz.write(("\n".join(messages) + "\n").encode())
    lbl_path = out / "labels.jsonl"
    lbl_path.write_text("\n".join(labels) + "\n", encoding="utf-8")
    manifest["sha256"] = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (msg_path, lbl_path)
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


MINI = {
    "drones": 2,
    "param_sets": [0],
    "normal_sessions": 6,
    "normal_s": 20.0,
    "prelude_s": 2.0,
    "attack_s": 6.0,
    "tail_s": 2.0,
    "gap_s": 5.0,
    "n_params": 150,
}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--seeds", help="comma-separated scenario seeds (default 1-5; --mini: 1-3)")
    ap.add_argument("--drones", type=int, default=3)
    ap.add_argument("--normal-sessions", type=int, default=84)
    ap.add_argument("--normal-seconds", type=float, default=180.0)
    ap.add_argument("--mini", action="store_true", help="small fixture for tests (2 drones)")
    ap.add_argument(
        "--hard-sessions",
        type=int,
        default=None,
        help="training-only sessions per hard-case family (ADR-0018; default 12, --mini: 0)",
    )
    args = ap.parse_args(argv)
    default_seeds = "1,2,3" if args.mini else "1,2,3,4,5"
    seeds = [int(s) for s in (args.seeds or default_seeds).split(",") if s.strip()]
    if args.mini:
        opts = Options(seeds=seeds, **MINI)  # type: ignore[arg-type]
        opts.hard_sessions = args.hard_sessions or 0
    else:
        opts = Options(
            drones=args.drones,
            seeds=seeds,
            normal_sessions=args.normal_sessions,
            normal_s=args.normal_seconds,
            hard_sessions=12 if args.hard_sessions is None else args.hard_sessions,
        )
    messages, labels, manifest = build(opts)
    write(args.out, messages, labels, manifest)
    print(
        json.dumps(
            {
                "out": str(args.out),
                "messages": len(messages),
                "labels": len(labels),
                "attack_runs": manifest["n_attack_runs"],
                "normal_sessions": manifest["n_normal_sessions"],
            }
        )
    )
    return 0


def iter_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    """Read a file this script wrote (used by tests)."""
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as fh:  # type: ignore[operator]
        for line in fh:
            if line.strip():
                yield json.loads(line)


if __name__ == "__main__":
    raise SystemExit(main())
