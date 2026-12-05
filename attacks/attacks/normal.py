"""Normal-flight generator (FR-14): realistic benign traffic for the "normal" dataset class.

For each of the drones it produces PX4-like telemetry, and from the real GCS (sys_id 255) it
produces a 1 Hz heartbeat plus **hard negatives** - legitimate commands that look superficially
like attacks but are not: an occasional mode change, a mission upload and a parameter-list read.
The detector must learn these are normal, so the dataset includes them. All of it is injected
through the proxy like the attacks, so ``mav:messages`` sees a realistic mix.
"""

from __future__ import annotations

import math
import random
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from attacks.config import AttackConfig, Role
from attacks.frames import Encoder, schedule

GCS_SYS_ID = 255
GCS_COMP_ID = 190
_CENTERS = [(473977000, 85456000), (473990000, 85470000), (473965000, 85440000)]  # lat/lon * 1e7
_EARTH_RADIUS_M = 6_371_008.8
_CIRCLE_M = _EARTH_RADIUS_M * math.radians(500e-7)  # the path's 500e-7 degree radius, in metres
_OMEGA = 2 * math.pi / 30.0  # rad/s: one circle every 30 s


@dataclass(frozen=True)
class _Planned:
    """A benign message before encoding: the sender's encoder assigns its seq in time order."""

    offset_s: float
    role: Role
    target_sys_id: int
    encoder: Encoder
    message: Any
    note: str


@dataclass(frozen=True)
class ScheduledSend:
    """A benign packet: when, which injection side, which drone's link, the bytes and a note."""

    offset_s: float
    role: Role
    target_sys_id: int
    data: bytes
    note: str


def _drone_telemetry(
    sys_id: int, center: tuple[int, int], duration_s: float, rng: random.Random
) -> Iterator[_Planned]:
    enc = Encoder(sys_id, 1)
    lat0, lon0 = center
    rates = {
        "heartbeat": 1.0,
        "attitude": 10.0,
        "global_position_int": 5.0,
        "gps_raw_int": 5.0,
        "vfr_hud": 4.0,
        "sys_status": 1.0,
        "battery_status": 1.0,
    }
    for kind, rate in rates.items():
        for off in schedule(rate, duration_s, rng, jitter=0.05):
            angle = _OMEGA * off  # a slow 30 s circle
            if kind == "heartbeat":
                msg = enc.encoder.heartbeat_encode(2, 12, 81 + 128, int(off), 4)  # armed, active
            elif kind == "attitude":
                msg = enc.encoder.attitude_encode(
                    int(off * 1000),
                    0.05 * math.sin(angle),
                    0.05 * math.cos(angle),
                    angle,
                    0.0,
                    0.0,
                    0.0,
                )
            elif kind == "global_position_int":
                lat = lat0 + int(500 * math.sin(angle))
                lon = lon0 + int(500 * math.cos(angle))
                # The velocity the drone reports is the derivative of that path (cm/s, north/east),
                # so position and velocity agree as on a real flight (gps_max_residual ~ 0).
                v_north = _CIRCLE_M * _OMEGA * math.cos(angle)
                v_east = -_CIRCLE_M * math.cos(math.radians(lat0 * 1e-7)) * _OMEGA * math.sin(angle)
                heading = int(math.degrees(math.atan2(v_east, v_north)) * 100) % 36000
                msg = enc.encoder.global_position_int_encode(
                    int(off * 1000),
                    lat,
                    lon,
                    20000,
                    20000,
                    round(v_north * 100),
                    round(v_east * 100),
                    0,
                    heading,
                )
            elif kind == "gps_raw_int":
                msg = enc.encoder.gps_raw_int_encode(
                    int(off * 1e6), 3, lat0, lon0, 20000, 120, 150, 500, 0, 12
                )
            elif kind == "vfr_hud":
                msg = enc.encoder.vfr_hud_encode(
                    5.0, 5.0, int(math.degrees(angle)) % 360, 55, 20.0, 0.0
                )
            elif kind == "sys_status":
                msg = enc.encoder.sys_status_encode(0, 0, 0, 300, 12300, 1500, 78, 0, 0, 0, 0, 0, 0)
            else:  # battery_status
                msg = enc.encoder.battery_status_encode(
                    0, 0, 0, 2500, [12300] + [0] * 9, 1500, 500, -1, 78
                )
            yield _Planned(off, Role.AS_DRONE, sys_id, enc, msg, f"{kind} (normal)")


def _gcs_traffic(
    drone_sys_ids: list[int], duration_s: float, rng: random.Random
) -> Iterator[_Planned]:
    enc = Encoder(GCS_SYS_ID, GCS_COMP_ID)
    for sys_id in drone_sys_ids:
        # 1 Hz GCS heartbeat to each drone.
        for off in schedule(1.0, duration_s, rng, jitter=0.05):
            yield _Planned(
                off,
                Role.AS_GCS,
                sys_id,
                enc,
                enc.encoder.heartbeat_encode(6, 8, 0, 0, 4),
                "GCS heartbeat (normal)",
            )
        # Hard negatives: legitimate operator actions, sparse (≤ 1/s) so they are not flooding.
        if duration_s >= 2:
            t_mode = rng.uniform(1.0, duration_s - 1.0)
            yield _Planned(
                t_mode,
                Role.AS_GCS,
                sys_id,
                enc,
                enc.encoder.set_mode_encode(sys_id, 1, 4),
                "SET_MODE by GCS (hard negative)",
            )
            t_param = rng.uniform(1.0, duration_s - 1.0)
            yield _Planned(
                t_param,
                Role.AS_GCS,
                sys_id,
                enc,
                enc.encoder.param_request_list_encode(sys_id, 1),
                "PARAM_REQUEST_LIST by GCS (hard negative)",
            )
            t_mission = rng.uniform(1.0, duration_s - 1.0)
            yield _Planned(
                t_mission,
                Role.AS_GCS,
                sys_id,
                enc,
                enc.encoder.mission_count_encode(sys_id, 1, 1),
                "MISSION_COUNT by GCS (hard negative)",
            )


def normal_flight(cfg: AttackConfig, duration_s: float, rng: random.Random) -> list[ScheduledSend]:
    """Benign traffic for every drone over ``duration_s``, by offset (reproducible per seed).

    Messages are planned first and encoded afterwards in send order, so every sender's sequence
    number goes up by one per frame, as on a real PX4 or GCS link. (Encoding while planning, one
    message kind after another, numbered all heartbeats before all attitudes: the live sequence
    numbers then jumped back and forth, which the detector rightly reads as a second sender.)
    """
    drone_sys_ids = [i + 1 for i in range(cfg.drones)]
    planned: list[_Planned] = []
    for sys_id in drone_sys_ids:
        planned.extend(
            _drone_telemetry(sys_id, _CENTERS[(sys_id - 1) % len(_CENTERS)], duration_s, rng)
        )
    planned.extend(_gcs_traffic(drone_sys_ids, duration_s, rng))
    planned.sort(key=lambda p: p.offset_s)  # stable: ties keep their planning order
    return [
        ScheduledSend(p.offset_s, p.role, p.target_sys_id, p.encoder.frame(p.message), p.note)
        for p in planned
    ]
