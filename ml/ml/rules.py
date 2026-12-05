"""Rule-based detection: the evaluation baseline (FR-18) and the fast-path rules (FR-24).

**Baseline** (:func:`baseline_predict`): what an analyst would write from the signal table in
CLAUDE.md, applied to the same window features as the models, so it is scored on exactly the same
test windows. Thresholds are physical or protocol limits, not fitted to the data.

**Fast path** (:class:`FastPathRules`): evaluated on every message as it arrives, so they alert
before the 1 s window fills (FR-24):

(a) ``unknown_sysid_command`` - a command-type message (COMMAND_LONG, SET_MODE, PARAM_SET, mission
    upload, RC override, ...) from a sys_id that is not a configured drone or GCS.
(b) ``sysid_two_endpoints`` - one sys_id seen on a link from two endpoints *interleaved*: at least
    two endpoint switches within ``window_s``. A legitimate change of endpoint switches once and
    stays; an impersonator keeps alternating with the real sender.
(c) ``telemetry_physics`` - a drone's telemetry contradicts itself (ADR-0015,
    :mod:`dronenet_common.physics`): VFR_HUD altitude vs. GLOBAL_POSITION_INT altitude, a roll or
    pitch change the reported body rates do not explain, or a pack voltage moving faster than the
    throttle explains. Of the two messages compared, the one from an endpoint that is not a known
    drone or GCS is the suspect (else the newer one); a frame seen before (a replay) is skipped.
(d) ``replayed_command`` - a command-type frame byte-identical to one already seen on the link
    (within ``frame_memory_s``), sent from an endpoint that is not a known drone or GCS (ADR-0017).
    A sender's own retry carries a new sequence number, so its bytes differ; identical bytes from a
    foreign endpoint are a captured frame sent again. Typed ``replay`` at the first repeat; the
    evidence cites the original frame and the repeats.

The attack type of a fast-path alert is a first guess from the messages involved (a PARAM_SET is
``param_tampering``, a repeated frame is ``replay``, a GPS message under a drone's sys_id is
``gps_tampering``, ...); the classifier refines it. A repeated HEARTBEAT is not replay evidence: its
payload is constant, so a fresh HEARTBEAT from an impersonator matches an old legitimate one
whenever the two senders' sequence numbers coincide (Phase 9-2, review finding D-1).
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field

from dronenet_common import AttackType
from dronenet_common.features import COMMAND_TYPES, WINDOW_S
from dronenet_common.physics import (
    DEFAULT_LIMITS,
    PhysicsLimits,
    attitude_rate_residual,
    baro_gps_alt_residual,
    battery_discharge_residual,
    battery_millivolts,
)
from ml.io import Msg

GPS_MESSAGES = frozenset({"GLOBAL_POSITION_INT", "GPS_RAW_INT", "GPS2_RAW", "GPS_INPUT"})
TELEMETRY_MESSAGES = frozenset(
    {
        "ATTITUDE",
        "ATTITUDE_QUATERNION",
        "HIGHRES_IMU",
        "SCALED_IMU",
        "RAW_IMU",
        "VFR_HUD",
        "SCALED_PRESSURE",
        "ALTITUDE",
        "BATTERY_STATUS",
        "SYS_STATUS",
    }
)
PARAM_WRITE = frozenset({"PARAM_SET"})
# Messages whose payload does not change from frame to frame: byte-identical copies arise without
# any replay (same sys/comp, same seq after a wrap), so they are never evidence of one.
CONSTANT_PAYLOAD = frozenset({"HEARTBEAT"})
MISSION_WRITE = frozenset(
    {
        "MISSION_COUNT",
        "MISSION_ITEM",
        "MISSION_ITEM_INT",
        "MISSION_CLEAR_ALL",
        "MISSION_SET_CURRENT",
    }
)


# ── baseline ───────────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class BaselineThresholds:
    gps_max_speed: float = 25.0  # m/s: beyond any multirotor in this fleet (PX4 caps ~12-20 m/s)
    gps_max_accel: float = 20.0  # m/s^2: ~2 g horizontal
    flood_rate: float = 150.0  # msgs/s on one link (normal ~28)
    duplicate_frames: int = 1  # identical frames in 1 s
    time_boot_regressions: int = 1  # the drone's clock going backwards
    endpoints_per_sysid: int = 2


def baseline_predict(
    features: Mapping[str, float], th: BaselineThresholds | None = None
) -> AttackType:
    th = th or BaselineThresholds()
    if features["gps_max_speed"] > th.gps_max_speed or features["gps_max_accel"] > th.gps_max_accel:
        return AttackType.GPS_TAMPERING
    if (
        features["duplicate_frame_count"] >= th.duplicate_frames
        or features["time_boot_regressions"] >= th.time_boot_regressions
    ):
        return AttackType.REPLAY
    if features["msg_rate"] >= th.flood_rate:
        return AttackType.FLOODING
    if features["unsigned_command_count"] > 0 and (
        features["unknown_sys_id_count"] > 0 or features["unknown_endpoint_count"] > 0
    ):
        return AttackType.COMMAND_INJECTION
    if features["endpoints_per_sysid_max"] >= th.endpoints_per_sysid:
        return AttackType.SPOOFED_SYSID
    return AttackType.NORMAL


# ── fast path ──────────────────────────────────────────────────────────────────────────────────
@dataclass
class RuleHit:
    rule: str
    attack_type: AttackType
    ts: float
    drone_id: int
    endpoint: tuple[str, int]  # the suspected attacker endpoint
    evidence: list[Msg] = field(default_factory=list)

    @property
    def model_version(self) -> str:
        return f"rule-{self.rule}"


def command_attack_type(msg_type: str) -> AttackType:
    if msg_type in PARAM_WRITE:
        return AttackType.PARAM_TAMPERING
    if msg_type in MISSION_WRITE:
        return AttackType.MISSION_TAMPERING
    return AttackType.COMMAND_INJECTION


RULE_NAMES: tuple[str, ...] = (
    "unknown_sysid_command",
    "sysid_two_endpoints",
    "telemetry_physics",
    "replayed_command",
)


class FastPathRules:
    """Per-message rules with bounded state (old entries are evicted as time advances).

    Each rule can be switched off (admin settings, ADR-0008). A switched-off rule still keeps its
    state up to date, so switching it back on does not start from an empty history.
    """

    def __init__(
        self,
        known_sys_ids: frozenset[int],
        known_endpoints: frozenset[tuple[str, int]],
        drone_sys_ids: frozenset[int],
        *,
        window_s: float = WINDOW_S,
        cooldown_s: float = 10.0,
        max_evidence: int = 20,
        frame_memory_s: float = 30.0,
        limits: PhysicsLimits = DEFAULT_LIMITS,
    ) -> None:
        self.known_sys_ids = known_sys_ids
        self.known_endpoints = known_endpoints
        self.drone_sys_ids = drone_sys_ids
        self.window_s = window_s
        self.cooldown_s = cooldown_s
        self.max_evidence = max_evidence
        self.frame_memory_s = frame_memory_s
        self._last_ep: dict[tuple[int, int], tuple[str, int]] = {}
        self._first_seen: dict[tuple[int, int, tuple[str, int]], float] = {}
        self._switches: dict[tuple[int, int], deque[float]] = {}
        self._recent: dict[tuple[int, tuple[str, int]], deque[Msg]] = {}
        self._frames: dict[int, dict[str, float]] = {}  # link -> raw frame -> first seen
        # link -> raw command frame -> its first copy (commands are rare: small, bounded by time)
        self._commands: dict[int, dict[str, Msg]] = {}
        self._fired: dict[tuple[int, tuple[str, int], str], float] = {}
        self.limits = limits
        # (drone_id, sys_id, slot) -> the last message of that kind (slot = msg type, or "gpi_alt")
        self._last_phys: dict[tuple[int, int, str], Msg] = {}
        self.enabled: dict[str, bool] = dict.fromkeys(RULE_NAMES, True)

    # state helpers
    def _remember(self, m: Msg) -> deque[Msg]:
        q = self._recent.setdefault((m.drone_id, m.endpoint), deque())
        q.append(m)
        while q and q[0].ts < m.ts - self.window_s:
            q.popleft()
        return q

    def _is_repeat(self, m: Msg) -> bool:
        if not m.raw_hex:
            return False
        seen = self._frames.setdefault(m.drone_id, {})
        first = seen.get(m.raw_hex)
        if first is None or m.ts - first > self.frame_memory_s:  # new, or forgotten: (re)record
            seen[m.raw_hex] = m.ts
            if len(seen) > 50_000:  # bound memory: forget frames older than frame_memory_s
                cutoff = m.ts - self.frame_memory_s
                for k in [k for k, t in seen.items() if t < cutoff]:
                    del seen[k]
            return False
        return m.ts - first <= self.frame_memory_s

    def _first_command(self, m: Msg) -> Msg | None:
        """The earlier copy of command frame ``m`` on this link, if any (else ``m`` is recorded)."""
        if not m.raw_hex or m.msg_type not in COMMAND_TYPES:
            return None
        seen = self._commands.setdefault(m.drone_id, {})
        for k in [k for k, v in seen.items() if v.ts < m.ts - self.frame_memory_s]:
            del seen[k]
        first = seen.get(m.raw_hex)
        if first is None:
            seen[m.raw_hex] = m
        return first

    def _cooldown(self, drone: int, ep: tuple[str, int], rule: str, ts: float) -> bool:
        key = (drone, ep, rule)
        last = self._fired.get(key)
        if last is not None and ts - last < self.cooldown_s:
            return True
        self._fired[key] = ts
        return False

    def check(self, m: Msg) -> list[RuleHit]:
        hits: list[RuleHit] = []
        repeat = self._is_repeat(m)  # also records the frame for replay detection
        original = self._first_command(m)
        recent = self._remember(m)

        # (a) unknown sys_id sending a command
        if (
            self.enabled["unknown_sysid_command"]
            and m.msg_type in COMMAND_TYPES
            and m.sys_id not in self.known_sys_ids
            and not self._cooldown(m.drone_id, m.endpoint, "unknown_sysid_command", m.ts)
        ):
            hits.append(
                RuleHit(
                    "unknown_sysid_command",
                    command_attack_type(m.msg_type),
                    m.ts,
                    m.drone_id,
                    m.endpoint,
                    list(recent)[-self.max_evidence :],
                )
            )

        # (b) one sys_id from two endpoints, interleaved
        key = (m.drone_id, m.sys_id)
        self._first_seen.setdefault((m.drone_id, m.sys_id, m.endpoint), m.ts)
        last = self._last_ep.get(key)
        self._last_ep[key] = m.endpoint
        if last is not None and last != m.endpoint:
            sw = self._switches.setdefault(key, deque())
            sw.append(m.ts)
            while sw and sw[0] < m.ts - self.window_s:
                sw.popleft()
            if len(sw) >= 2 and self.enabled["sysid_two_endpoints"]:
                intruder = self._intruder(m, last)
                if not self._cooldown(m.drone_id, intruder, "sysid_two_endpoints", m.ts):
                    evidence = list(self._recent.get((m.drone_id, intruder), ()))
                    hits.append(
                        RuleHit(
                            "sysid_two_endpoints",
                            self._impersonation_type(m.drone_id, m.sys_id, evidence),
                            m.ts,
                            m.drone_id,
                            intruder,
                            evidence[-self.max_evidence :],
                        )
                    )

        # (d) a command frame seen before, re-sent from a foreign endpoint
        if (
            original is not None
            and self.enabled["replayed_command"]
            and m.endpoint not in self.known_endpoints
            and not self._cooldown(m.drone_id, m.endpoint, "replayed_command", m.ts)
        ):
            repeats = [e for e in recent if e is not original][-(self.max_evidence - 1) :]
            hits.append(
                RuleHit(
                    "replayed_command",
                    AttackType.REPLAY,
                    m.ts,
                    m.drone_id,
                    m.endpoint,
                    [original, *repeats],  # what was captured, then what was sent again
                )
            )

        # (c) physically inconsistent telemetry (a replayed frame is old, not inconsistent)
        if not repeat and m.sys_id in self.drone_sys_ids:
            hit = self._physics(m)
            if hit is not None:
                hits.append(hit)
        return hits

    # (c) telemetry_physics
    def _physics(self, m: Msg) -> RuleHit | None:
        """Compare ``m`` with the drone's previous related message; a hit if physics disagrees."""
        lim = self.limits
        key = (m.drone_id, m.sys_id)
        other: Msg | None = None
        bad = False
        if m.msg_type == "ATTITUDE":
            other = self._last_phys.get((*key, "ATTITUDE"))
            if other is not None and 0 < m.ts - other.ts <= lim.max_dt_s:
                r = attitude_rate_residual(other.payload, m.payload, m.ts - other.ts)
                bad = r is not None and r > lim.attitude_rad
        elif m.msg_type in ("VFR_HUD", "GLOBAL_POSITION_INT"):
            is_vfr = m.msg_type == "VFR_HUD"
            other = self._last_phys.get((*key, "GLOBAL_POSITION_INT" if is_vfr else "VFR_HUD"))
            if other is not None and abs(m.ts - other.ts) <= lim.max_dt_s:
                vfr, gpi = (m, other) if is_vfr else (other, m)
                v, g = vfr.payload.get("alt"), gpi.payload.get("alt")
                rel = gpi.payload.get("relative_alt")
                if _finite(v) and _finite(g):
                    r = baro_gps_alt_residual(
                        float(v), float(g), float(rel) if _finite(rel) else None
                    )
                    bad = r > lim.baro_gps_alt_m
        elif m.msg_type in ("SYS_STATUS", "BATTERY_STATUS"):
            other = self._last_phys.get((*key, m.msg_type))
            cur = battery_millivolts(m.msg_type, m.payload)
            prev = None if other is None else battery_millivolts(other.msg_type, other.payload)
            if (
                other is not None
                and cur is not None
                and prev is not None
                and 0 <= m.ts - other.ts <= lim.battery_max_dt_s
            ):
                hud = self._last_phys.get((*key, "VFR_HUD"))
                throttle = hud.payload.get("throttle") if hud is not None else None
                dt = m.ts - other.ts
                r = battery_discharge_residual(
                    prev, cur, dt, float(throttle) if _finite(throttle) else None, lim
                )
                bad = r > lim.battery_mv_per_s
        else:
            return None
        self._last_phys[(*key, m.msg_type)] = m
        if not bad or other is None or not self.enabled["telemetry_physics"]:
            return None
        culprit = self._suspect(m, other)
        if self._cooldown(m.drone_id, culprit.endpoint, "telemetry_physics", m.ts):
            return None
        evidence = list(self._recent.get((m.drone_id, culprit.endpoint), ()))
        if culprit not in evidence:
            evidence.append(culprit)
        attack = (
            AttackType.GPS_TAMPERING
            if culprit.msg_type == "GLOBAL_POSITION_INT"
            else AttackType.TELEMETRY_TAMPERING
        )
        return RuleHit(
            "telemetry_physics",
            attack,
            m.ts,
            m.drone_id,
            culprit.endpoint,
            evidence[-self.max_evidence :],
        )

    def _suspect(self, m: Msg, other: Msg) -> Msg:
        """Of two contradicting messages: the one from an unknown endpoint, else the newer."""
        m_known = m.endpoint in self.known_endpoints
        o_known = other.endpoint in self.known_endpoints
        if m_known and not o_known:
            return other
        return m

    def _intruder(self, m: Msg, other: tuple[str, int]) -> tuple[str, int]:
        a_known, b_known = (
            m.endpoint in self.known_endpoints,
            other in self.known_endpoints,
        )
        if a_known != b_known:
            return other if a_known else m.endpoint
        first_a = self._first_seen.get((m.drone_id, m.sys_id, m.endpoint), m.ts)
        first_b = self._first_seen.get((m.drone_id, m.sys_id, other), m.ts)
        return m.endpoint if first_a >= first_b else other  # the newcomer

    def _impersonation_type(self, drone: int, sys_id: int, evidence: list[Msg]) -> AttackType:
        seen = self._frames.get(drone, {})
        if any(
            e.raw_hex
            and e.msg_type not in CONSTANT_PAYLOAD
            and 0 < e.ts - seen.get(e.raw_hex, e.ts) <= self.frame_memory_s
            for e in evidence
        ):
            return AttackType.REPLAY  # the intruder re-sends frames already seen on this link
        types = {e.msg_type for e in evidence}
        commands = sorted(t for t in types if t in COMMAND_TYPES)
        if commands:
            return command_attack_type(commands[0])
        if sys_id in self.drone_sys_ids:
            if types & GPS_MESSAGES:
                return AttackType.GPS_TAMPERING
            if types & TELEMETRY_MESSAGES:
                return AttackType.TELEMETRY_TAMPERING
        return AttackType.SPOOFED_SYSID


def _finite(v: object) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)
