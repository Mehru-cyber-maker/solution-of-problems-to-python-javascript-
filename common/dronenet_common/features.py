"""Window features — the ONLY feature implementation (sensor, ML training and ML inference).

Windows are per drone (``drone_id`` = the proxied link) and slide: length ``WINDOW_S`` = 1 s,
evaluated every ``HOP_S`` = 100 ms. A window ending at ``t`` holds the messages with
``t - WINDOW_S < ts <= t``.

Window ends are computed from an integer hop index, ``end = k / HOPS_PER_S`` (:func:`hop_end`),
never by adding ``HOP_S`` repeatedly: at epoch magnitude (~1.8e9 s) a double has a resolution of
2.4e-7 s, so ``end += 0.1`` loses ~1e-7 s per hop and drifts by milliseconds over a long flight
(ADR-0009). ``k / HOPS_PER_S`` is the double nearest the exact decimal boundary, so offline
dataset building, live inference and the agent's ``run_anomaly_model`` agree on every boundary.

Training and inference both use :class:`SlidingWindows` (and through it :func:`window_features`),
so the features are computed by the same code in both places (no train/serve skew).

Definitions (n = messages in the window):

- ``msg_rate``: n / WINDOW_S (messages per second)
- ``size_mean``, ``size_std``: mean / population std of payload ``length`` (bytes); 0 if n = 0
- ``iat_mean``, ``iat_std``, ``iat_min``: inter-arrival times (s) between consecutive messages by
  ``ts``; with fewer than 2 messages: mean = min = WINDOW_S, std = 0 ("no traffic")
- ``seq_gap_count``: consecutive pairs per (sys_id, comp_id) with (seq2 - seq1) mod 256 in 2..128
- ``seq_repeat_count``: ... with difference 0 (same seq again)
- ``seq_backwards_count``: ... with difference 129..255 (sequence went backwards)
- ``unknown_sys_id_count``: messages whose sys_id is not a known drone/GCS sys_id
- ``unknown_endpoint_count``: messages whose (src_ip, src_port) is not a known drone/GCS endpoint
- ``endpoints_per_sysid_max``: max over sys_ids of the number of distinct (src_ip, src_port)
- ``unsigned_command_count``: command-type messages (:data:`COMMAND_TYPES`) that are not signed
- ``command_ratio``: command-type messages / n (0 if n = 0)
- ``unknown_param_write_count``: PARAM_SET messages from an unknown sender (sys_id or endpoint not
  known; v2)
- ``unknown_mission_write_count``: mission-upload messages (:data:`MISSION_WRITE_TYPES`) from an
  unknown sender (v2)
- ``duplicate_frame_count``: n - number of distinct frames (raw bytes, or header+payload if no
  raw_hex)
- ``time_boot_regressions``: pairs of consecutive messages from the drone (sys_id = drone_id), per
  comp_id, where ``time_boot_ms`` decreases (replayed old frames)
- ``gps_max_speed``: max horizontal speed (m/s) implied by consecutive GLOBAL_POSITION_INT fixes of
  the drone; dt from ``time_boot_ms`` (fallback: ``ts``)
- ``gps_max_accel``: max |speed change| / dt (m/s²) between consecutive implied speeds
- ``gps_max_residual``: max distance (m) between the actual displacement and the displacement
  predicted from the first fix's velocity (vx north, vy east, cm/s) * dt
- ``baro_gps_alt_residual`` (v3): max over the drone's messages, in time order, of
  :func:`~dronenet_common.physics.baro_gps_alt_residual` between each VFR_HUD / GLOBAL_POSITION_INT
  and the latest message of the other kind, if at most ``max_dt_s`` apart (m)
- ``attitude_rate_residual`` (v3): max of :func:`~dronenet_common.physics.attitude_rate_residual`
  over consecutive ATTITUDE messages of the drone (0 < dt <= ``max_dt_s``; rad)
- ``battery_discharge_residual`` (v3): max of
  :func:`~dronenet_common.physics.battery_discharge_residual` over consecutive battery reports of
  one type (SYS_STATUS or BATTERY_STATUS) of the drone, 0 <= dt <= ``battery_max_dt_s``, with the
  throttle of the latest VFR_HUD before the later report (mV/s)

The three v3 features are the residuals of the fast-path rule ``telemetry_physics`` (ADR-0015), as
window maxima, so the classifier learns them too (ADR-0018). They read only the drone's own sys_id,
like the GPS features. "Consecutive" includes frames from any endpoint: an injected message next to
a real one is exactly the contradiction they measure.

Distances use a local equirectangular projection (accurate to < 0.1% for fixes < 10 km apart).
"""

from __future__ import annotations

import json
import math
from collections import deque
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any, Protocol

from dronenet_common.physics import (
    DEFAULT_LIMITS,
    attitude_rate_residual,
    baro_gps_alt_residual,
    battery_discharge_residual,
    battery_millivolts,
)

# v2 (ADR-0005): + unknown_param_write_count, unknown_mission_write_count ("param write / mission
# upload from an unknown endpoint" in CLAUDE.md's attack -> signal table; v1 could not tell a
# PARAM_SET from a COMMAND_LONG, nor who sent it).
# v3 (ADR-0018): + the three physics residuals (baro vs GPS altitude, attitude vs body rates,
# battery discharge vs throttle), until then only a fast-path rule.
FEATURES_VERSION = 3
WINDOW_S = 1.0
HOPS_PER_S = 10  # window ends are k / HOPS_PER_S for integer k (ADR-0009)
HOP_S = 1 / HOPS_PER_S
EARTH_RADIUS_M = 6_371_008.8

COMMAND_TYPES: frozenset[str] = frozenset(
    {
        "COMMAND_LONG",
        "COMMAND_INT",
        "SET_MODE",
        "PARAM_SET",
        "MISSION_COUNT",
        "MISSION_ITEM",
        "MISSION_ITEM_INT",
        "MISSION_CLEAR_ALL",
        "MISSION_SET_CURRENT",
        "RC_CHANNELS_OVERRIDE",
        "MANUAL_CONTROL",
        "SET_POSITION_TARGET_LOCAL_NED",
        "SET_POSITION_TARGET_GLOBAL_INT",
        "SET_ATTITUDE_TARGET",
    }
)

PARAM_WRITE_TYPES: frozenset[str] = frozenset({"PARAM_SET"})
MISSION_WRITE_TYPES: frozenset[str] = frozenset(
    {"MISSION_COUNT", "MISSION_ITEM", "MISSION_ITEM_INT", "MISSION_CLEAR_ALL"}
)

FEATURE_NAMES: tuple[str, ...] = (
    "msg_rate",
    "size_mean",
    "size_std",
    "iat_mean",
    "iat_std",
    "iat_min",
    "seq_gap_count",
    "seq_repeat_count",
    "seq_backwards_count",
    "unknown_sys_id_count",
    "unknown_endpoint_count",
    "endpoints_per_sysid_max",
    "unsigned_command_count",
    "command_ratio",
    "unknown_param_write_count",
    "unknown_mission_write_count",
    "duplicate_frame_count",
    "time_boot_regressions",
    "gps_max_speed",
    "gps_max_accel",
    "gps_max_residual",
    "baro_gps_alt_residual",
    "attitude_rate_residual",
    "battery_discharge_residual",
)


class MessageLike(Protocol):
    """The fields of a ``mav:messages`` entry that features use (MavMessage satisfies it)."""

    ts: float
    drone_id: int
    src_ip: str
    src_port: int
    sys_id: int
    comp_id: int
    seq: int
    msg_type: str
    length: int
    signed: bool
    payload: Mapping[str, Any]
    raw_hex: str | None


@dataclass(frozen=True)
class FeatureContext:
    """Static knowledge about the legitimate system (from sensor/inference config)."""

    known_sys_ids: frozenset[int]
    known_endpoints: frozenset[tuple[str, int]] = field(default_factory=frozenset)


def _mean_std(values: Sequence[float]) -> tuple[float, float]:
    n = len(values)
    mean = sum(values) / n
    return mean, math.sqrt(sum((v - mean) ** 2 for v in values) / n)


def _seq_counts(msgs: Sequence[MessageLike]) -> tuple[int, int, int]:
    last: dict[tuple[int, int], int] = {}
    gaps = repeats = backwards = 0
    for m in msgs:
        key = (m.sys_id, m.comp_id)
        if key in last:
            d = (m.seq - last[key]) % 256
            if d == 0:
                repeats += 1
            elif 2 <= d <= 128:
                gaps += 1
            elif d > 128:
                backwards += 1
        last[key] = m.seq
    return gaps, repeats, backwards


def _frame_key(m: MessageLike) -> str:
    if m.raw_hex:
        return m.raw_hex
    payload = json.dumps(m.payload, sort_keys=True, separators=(",", ":"))
    return f"{m.sys_id}/{m.comp_id}/{m.seq}/{m.msg_type}/{payload}"


def _time_boot_regressions(msgs: Sequence[MessageLike], drone_id: int) -> int:
    last: dict[int, int] = {}
    count = 0
    for m in msgs:
        tb = m.payload.get("time_boot_ms")
        if m.sys_id != drone_id or not isinstance(tb, int):
            continue
        if m.comp_id in last and tb < last[m.comp_id]:
            count += 1
        last[m.comp_id] = tb
    return count


def _gps_features(msgs: Sequence[MessageLike], drone_id: int) -> tuple[float, float, float]:
    fixes = [
        m
        for m in msgs
        if m.msg_type == "GLOBAL_POSITION_INT"
        and m.sys_id == drone_id
        and all(isinstance(m.payload.get(k), int | float) for k in ("lat", "lon"))
    ]
    max_speed = max_accel = max_residual = 0.0
    prev_speed: float | None = None
    for a, b in pairwise(fixes):
        tb_a, tb_b = a.payload.get("time_boot_ms"), b.payload.get("time_boot_ms")
        if isinstance(tb_a, int) and isinstance(tb_b, int) and tb_b > tb_a:
            dt = (tb_b - tb_a) / 1000.0
        else:
            dt = b.ts - a.ts
        if dt <= 0:
            continue
        lat_a, lat_b = a.payload["lat"] * 1e-7, b.payload["lat"] * 1e-7
        lon_a, lon_b = a.payload["lon"] * 1e-7, b.payload["lon"] * 1e-7
        north = EARTH_RADIUS_M * math.radians(lat_b - lat_a)
        east = (
            EARTH_RADIUS_M
            * math.radians(lon_b - lon_a)
            * math.cos(math.radians((lat_a + lat_b) / 2))
        )
        speed = math.hypot(north, east) / dt
        max_speed = max(max_speed, speed)
        if prev_speed is not None:
            max_accel = max(max_accel, abs(speed - prev_speed) / dt)
        prev_speed = speed
        vx, vy = a.payload.get("vx"), a.payload.get("vy")
        if isinstance(vx, int | float) and isinstance(vy, int | float):
            pred_n, pred_e = vx / 100.0 * dt, vy / 100.0 * dt
            max_residual = max(max_residual, math.hypot(north - pred_n, east - pred_e))
    return max_speed, max_accel, max_residual


def _finite(v: object) -> float | None:
    if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
        return None
    return float(v)


def _physics_features(msgs: Sequence[MessageLike], drone_id: int) -> tuple[float, float, float]:
    """(baro_gps_alt, attitude_rate, battery_discharge) residual maxima (module docstring)."""
    lim = DEFAULT_LIMITS
    alt = att = bat = 0.0
    last: dict[str, MessageLike] = {}
    for m in msgs:
        if m.sys_id != drone_id:
            continue
        t = m.msg_type
        if t in ("VFR_HUD", "GLOBAL_POSITION_INT"):
            other = last.get("GLOBAL_POSITION_INT" if t == "VFR_HUD" else "VFR_HUD")
            if other is not None and m.ts - other.ts <= lim.max_dt_s:
                vfr, gpi = (m, other) if t == "VFR_HUD" else (other, m)
                v, g = _finite(vfr.payload.get("alt")), _finite(gpi.payload.get("alt"))
                if v is not None and g is not None:
                    alt = max(
                        alt,
                        baro_gps_alt_residual(v, g, _finite(gpi.payload.get("relative_alt"))),
                    )
        elif t == "ATTITUDE":
            prev = last.get(t)
            if prev is not None and 0 < m.ts - prev.ts <= lim.max_dt_s:
                r = attitude_rate_residual(prev.payload, m.payload, m.ts - prev.ts)
                if r is not None:
                    att = max(att, r)
        elif t in ("SYS_STATUS", "BATTERY_STATUS"):
            prev = last.get(t)
            cur_mv = battery_millivolts(t, m.payload)
            prev_mv = None if prev is None else battery_millivolts(t, prev.payload)
            if (
                prev is not None
                and cur_mv is not None
                and prev_mv is not None
                and 0 <= m.ts - prev.ts <= lim.battery_max_dt_s
            ):
                hud = last.get("VFR_HUD")
                throttle = None if hud is None else _finite(hud.payload.get("throttle"))
                bat = max(
                    bat, battery_discharge_residual(prev_mv, cur_mv, m.ts - prev.ts, throttle, lim)
                )
        else:
            continue
        last[t] = m
    return alt, att, bat


def window_features(
    msgs: Sequence[MessageLike], ctx: FeatureContext, drone_id: int
) -> dict[str, float]:
    """Features of one window: ``msgs`` sorted by ``ts``, all from ``drone_id``'s link."""
    n = len(msgs)
    out = dict.fromkeys(FEATURE_NAMES, 0.0)
    out["iat_mean"] = out["iat_min"] = WINDOW_S
    if n == 0:
        return out

    out["msg_rate"] = n / WINDOW_S
    out["size_mean"], out["size_std"] = _mean_std([float(m.length) for m in msgs])
    if n >= 2:
        iats = [b.ts - a.ts for a, b in pairwise(msgs)]
        out["iat_mean"], out["iat_std"] = _mean_std(iats)
        out["iat_min"] = min(iats)

    gaps, repeats, backwards = _seq_counts(msgs)
    out["seq_gap_count"], out["seq_repeat_count"], out["seq_backwards_count"] = (
        float(gaps),
        float(repeats),
        float(backwards),
    )

    out["unknown_sys_id_count"] = float(sum(m.sys_id not in ctx.known_sys_ids for m in msgs))
    out["unknown_endpoint_count"] = float(
        sum((m.src_ip, m.src_port) not in ctx.known_endpoints for m in msgs)
    )
    endpoints: dict[int, set[tuple[str, int]]] = {}
    for m in msgs:
        endpoints.setdefault(m.sys_id, set()).add((m.src_ip, m.src_port))
    out["endpoints_per_sysid_max"] = float(max(len(e) for e in endpoints.values()))

    commands = [m for m in msgs if m.msg_type in COMMAND_TYPES]
    out["unsigned_command_count"] = float(sum(not m.signed for m in commands))
    out["command_ratio"] = len(commands) / n
    unknown = [
        m
        for m in msgs
        if m.sys_id not in ctx.known_sys_ids or (m.src_ip, m.src_port) not in ctx.known_endpoints
    ]
    out["unknown_param_write_count"] = float(sum(m.msg_type in PARAM_WRITE_TYPES for m in unknown))
    out["unknown_mission_write_count"] = float(
        sum(m.msg_type in MISSION_WRITE_TYPES for m in unknown)
    )

    out["duplicate_frame_count"] = float(n - len({_frame_key(m) for m in msgs}))
    out["time_boot_regressions"] = float(_time_boot_regressions(msgs, drone_id))
    out["gps_max_speed"], out["gps_max_accel"], out["gps_max_residual"] = _gps_features(
        msgs, drone_id
    )
    (
        out["baro_gps_alt_residual"],
        out["attitude_rate_residual"],
        out["battery_discharge_residual"],
    ) = _physics_features(msgs, drone_id)
    return out


def to_vector(features: Mapping[str, float]) -> list[float]:
    """Features in :data:`FEATURE_NAMES` order (model input)."""
    return [float(features[name]) for name in FEATURE_NAMES]


@dataclass(frozen=True)
class WindowResult:
    drone_id: int
    window_end: float
    n_messages: int
    features: dict[str, float]
    # The window's messages, oldest first (inference cites them as alert evidence).
    messages: tuple[MessageLike, ...] = field(default=(), repr=False, compare=False)


class SlidingWindows:
    """Per-drone sliding windows. Used live by inference and offline by the dataset builder.

    Messages must be added in non-decreasing ``ts`` order per drone (the sensor's clock
    guarantees it).
    """

    def __init__(self, ctx: FeatureContext, window_s: float = WINDOW_S) -> None:
        self.ctx = ctx
        self.window_s = window_s
        self._buffers: dict[int, deque[MessageLike]] = {}

    def add(self, msg: MessageLike) -> None:
        self._buffers.setdefault(msg.drone_id, deque()).append(msg)

    def drones(self) -> list[int]:
        return sorted(self._buffers)

    def compute(self, drone_id: int, window_end: float) -> WindowResult:
        """Evict messages older than the window; features for ``(window_end - W, window_end]``."""
        buf = self._buffers.setdefault(drone_id, deque())
        start = round(window_end - self.window_s, 9)  # avoid 1.1 - 1.0 = 0.10000000000000009
        while buf and buf[0].ts <= start:
            buf.popleft()
        msgs = [m for m in buf if m.ts <= window_end]
        return WindowResult(
            drone_id,
            window_end,
            len(msgs),
            window_features(msgs, self.ctx, drone_id),
            tuple(msgs),
        )


def hop_end(k: int, hops_per_s: int = HOPS_PER_S) -> float:
    """The end of hop ``k``: ``k / hops_per_s``, correctly rounded (no accumulated error)."""
    return k / hops_per_s


def hop_index(ts: float, hops_per_s: int = HOPS_PER_S) -> int:
    """The first hop whose window contains ``ts``: the smallest ``k`` with ``hop_end(k) >= ts``.

    ``ceil(ts * n)`` can be off by one when ``ts * n`` rounds, so the result is checked against
    :func:`hop_end` itself, the same comparison the windows use.
    """
    if hops_per_s < 1:
        raise ValueError(f"hops_per_s must be a positive integer, not {hops_per_s}")
    k = math.ceil(ts * hops_per_s)
    while hop_end(k - 1, hops_per_s) >= ts:
        k -= 1
    while hop_end(k, hops_per_s) < ts:
        k += 1
    return k


def iter_windows(
    messages: Iterable[MessageLike],
    ctx: FeatureContext,
    hops_per_s: int = HOPS_PER_S,
    window_s: float = WINDOW_S,
) -> Iterator[WindowResult]:
    """Offline windowing for dataset building: same code path as live inference.

    ``messages`` must be sorted by ``ts``. Window ends are ``hop_end(k)`` for consecutive integers
    ``k`` and are emitted for every drone seen so far, from the first message's hop until the last
    message's hop.
    """
    windows = SlidingWindows(ctx, window_s)
    k: int | None = None
    for msg in messages:
        if k is None:
            k = hop_index(msg.ts, hops_per_s)
        while msg.ts > hop_end(k, hops_per_s):
            end = hop_end(k, hops_per_s)
            for drone in windows.drones():
                yield windows.compute(drone, end)
            k += 1
        windows.add(msg)
    if k is not None:
        end = hop_end(k, hops_per_s)
        for drone in windows.drones():
            yield windows.compute(drone, end)
