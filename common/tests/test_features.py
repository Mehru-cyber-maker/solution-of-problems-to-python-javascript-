"""Feature tests. Every expected value is worked out by hand in the comment next to it,
not copied from the code's output (Phase 3a acceptance)."""

from __future__ import annotations

import math
from typing import Any

import pytest

from dronenet_common.features import (
    FEATURE_NAMES,
    HOP_S,
    HOPS_PER_S,
    WINDOW_S,
    FeatureContext,
    SlidingWindows,
    hop_end,
    hop_index,
    iter_windows,
    to_vector,
    window_features,
)
from dronenet_common.models import MavMessage

DRONE = ("127.0.0.1", 14580)
GCS = ("127.0.0.1", 14550)
ATTACKER = ("127.0.0.1", 14999)
CTX = FeatureContext(known_sys_ids=frozenset({1, 255}), known_endpoints=frozenset({DRONE, GCS}))


def msg(
    ts: float,
    *,
    sys_id: int = 1,
    comp_id: int = 1,
    seq: int = 0,
    msg_type: str = "HEARTBEAT",
    length: int = 9,
    signed: bool = False,
    payload: dict[str, Any] | None = None,
    src: tuple[str, int] = DRONE,
    raw_hex: str | None = None,
    drone_id: int = 1,
) -> MavMessage:
    return MavMessage(
        schema_version=1,
        ts=ts,
        drone_id=drone_id,
        src_ip=src[0],
        src_port=src[1],
        dst_port=14550,
        sys_id=sys_id,
        comp_id=comp_id,
        seq=seq,
        msg_id=0,
        msg_type=msg_type,
        length=length,
        signed=signed,
        payload=payload or {},
        direction="drone_to_gcs",
        raw_hex=raw_hex,
    )


def test_feature_names_are_unique_and_complete() -> None:
    # v2: 19 + 2 write counts; v3: + 3 physics residuals (ADR-0018)
    assert len(FEATURE_NAMES) == len(set(FEATURE_NAMES)) == 24
    assert set(window_features([], CTX, 1)) == set(FEATURE_NAMES)


def test_empty_window_means_no_traffic() -> None:
    f = window_features([], CTX, 1)
    assert f["msg_rate"] == 0
    # No traffic is treated as one long gap: mean = min = window length, std = 0.
    assert f["iat_mean"] == f["iat_min"] == WINDOW_S
    assert f["iat_std"] == 0
    assert all(f[k] == 0 for k in FEATURE_NAMES if k not in {"iat_mean", "iat_min"})


def test_rate_size_and_inter_arrival_stats() -> None:
    msgs = [
        msg(10.0, length=9, seq=0),
        msg(10.25, length=28, seq=1),
        msg(10.5, length=9, seq=2),
        msg(11.0, length=28, seq=3),
    ]
    f = window_features(msgs, CTX, 1)
    assert f["msg_rate"] == 4.0  # 4 messages / 1 s
    assert f["size_mean"] == 18.5  # (9 + 28 + 9 + 28) / 4
    assert f["size_std"] == pytest.approx(9.5)  # every value is 9.5 from the mean
    # gaps: 0.25, 0.25, 0.5 -> mean 1/3; deviations -1/12, -1/12, +1/6 -> variance 1/72
    assert f["iat_mean"] == pytest.approx(1 / 3)
    assert f["iat_std"] == pytest.approx(math.sqrt(1 / 72))  # 0.117851
    assert f["iat_min"] == 0.25


def test_sequence_gaps_repeats_backwards_with_wraparound() -> None:
    # (sys 1, comp 1): 254 -> 255 ok, 255 -> 0 ok (wraps at 255), 0 -> 0 repeat,
    # 0 -> 3 gap (2 frames missing), 3 -> 1 backwards ((1 - 3) mod 256 = 254).
    # (sys 255, comp 190) runs 7 -> 8 interleaved and must not disturb sys 1's counting.
    seqs = [
        (1, 1, 254),
        (255, 190, 7),
        (1, 1, 255),
        (1, 1, 0),
        (255, 190, 8),
        (1, 1, 0),
    ]
    seqs += [(1, 1, 3), (1, 1, 1)]
    msgs = [
        msg(10 + i * 0.01, sys_id=s, comp_id=c, seq=q, src=GCS if s == 255 else DRONE)
        for i, (s, c, q) in enumerate(seqs)
    ]
    f = window_features(msgs, CTX, 1)
    assert (f["seq_gap_count"], f["seq_repeat_count"], f["seq_backwards_count"]) == (
        1,
        1,
        1,
    )


def test_unknown_sys_ids_endpoints_and_endpoints_per_sysid() -> None:
    msgs = [
        msg(10.0, sys_id=1, src=DRONE),
        msg(10.1, sys_id=255, src=GCS),
        msg(10.2, sys_id=42, src=ATTACKER),
        msg(10.3, sys_id=42, src=ATTACKER, seq=1),
        msg(10.4, sys_id=1, src=ATTACKER, seq=1),  # someone else using the drone's sys_id
    ]
    f = window_features(msgs, CTX, 1)
    assert f["unknown_sys_id_count"] == 2  # the two sys 42 messages
    assert f["unknown_endpoint_count"] == 3  # every message from 14999
    assert f["endpoints_per_sysid_max"] == 2  # sys 1 seen from 14580 and 14999


def test_unsigned_commands_and_command_ratio() -> None:
    msgs = [
        msg(10.0, msg_type="COMMAND_LONG", signed=False),
        msg(10.1, msg_type="COMMAND_LONG", signed=True, seq=1),
        msg(10.2, msg_type="SET_MODE", signed=False, seq=2),
        msg(10.3, msg_type="HEARTBEAT", seq=3),
    ]
    f = window_features(msgs, CTX, 1)
    assert f["unsigned_command_count"] == 2  # COMMAND_LONG + SET_MODE, both unsigned
    assert f["command_ratio"] == 0.75  # 3 commands / 4 messages
    assert f["unknown_param_write_count"] == f["unknown_mission_write_count"] == 0


def test_param_and_mission_writes_from_unknown_senders() -> None:
    """v2 (ADR-0005): parameter writes / mission uploads from a sender outside the system."""
    msgs = [
        msg(10.0, msg_type="PARAM_SET", sys_id=255, src=GCS),  # the real GCS: not counted
        msg(10.1, msg_type="PARAM_SET", sys_id=42, src=ATTACKER, seq=1),  # unknown sys_id+endpoint
        msg(10.2, msg_type="PARAM_SET", sys_id=255, src=ATTACKER, seq=2),  # GCS sys_id, new port
        msg(10.3, msg_type="PARAM_REQUEST_READ", sys_id=42, src=ATTACKER, seq=3),  # a read
        msg(10.4, msg_type="MISSION_COUNT", sys_id=42, src=ATTACKER, seq=4),
        msg(10.5, msg_type="MISSION_ITEM_INT", sys_id=42, src=ATTACKER, seq=5),
        msg(10.6, msg_type="MISSION_ITEM_INT", sys_id=255, src=GCS, seq=6),  # the real GCS
        msg(10.7, msg_type="MISSION_REQUEST_INT", seq=7),  # the drone asking: not an upload
    ]
    f = window_features(msgs, CTX, 1)
    assert f["unknown_param_write_count"] == 2  # the 2 PARAM_SET from the attacker's port
    assert f["unknown_mission_write_count"] == 2  # MISSION_COUNT + 1 item from the attacker
    assert f["unsigned_command_count"] == 6  # every PARAM_SET + mission write, any sender


def test_duplicate_frames_by_raw_bytes_and_by_content() -> None:
    raw = [
        msg(10.0, raw_hex="fd01"),
        msg(10.1, raw_hex="fd01"),
        msg(10.2, raw_hex="fd02"),
    ]
    assert window_features(raw, CTX, 1)["duplicate_frame_count"] == 1  # 3 frames, 2 distinct

    same = [msg(10.0, seq=5, payload={"a": 1}), msg(10.1, seq=5, payload={"a": 1})]
    assert window_features(same, CTX, 1)["duplicate_frame_count"] == 1  # identical header+payload

    # Normal HEARTBEATs have the same payload but a new seq every time: not duplicates.
    normal = [msg(10.0, seq=5, payload={"a": 1}), msg(10.1, seq=6, payload={"a": 1})]
    assert window_features(normal, CTX, 1)["duplicate_frame_count"] == 0


def test_time_boot_regressions_only_for_the_drone() -> None:
    msgs = [
        msg(10.0, msg_type="ATTITUDE", payload={"time_boot_ms": 1000}),
        msg(10.1, msg_type="ATTITUDE", payload={"time_boot_ms": 1100}, seq=1),
        msg(10.2, msg_type="ATTITUDE", payload={"time_boot_ms": 500}, seq=2),  # regression
        msg(10.3, msg_type="ATTITUDE", payload={"time_boot_ms": 600}, seq=3),
        # another component of the drone has its own counter: 50 after 1100 is not a regression
        msg(10.4, comp_id=2, msg_type="ATTITUDE", payload={"time_boot_ms": 50}),
        # a different system is ignored
        msg(
            10.5,
            sys_id=42,
            msg_type="ATTITUDE",
            payload={"time_boot_ms": 1},
            src=ATTACKER,
        ),
    ]
    assert window_features(msgs, CTX, 1)["time_boot_regressions"] == 1


def gpos(
    ts: float, tb: int | None, lat_deg: float, lon_deg: float, vx: int = 0, vy: int = 0
) -> Any:
    payload: dict[str, Any] = {"lat": round(lat_deg * 1e7), "lon": round(lon_deg * 1e7)}
    payload |= {"vx": vx, "vy": vy}
    if tb is not None:
        payload["time_boot_ms"] = tb
    return msg(ts, msg_type="GLOBAL_POSITION_INT", payload=payload, length=28)


# 0.0001° of latitude = R · 0.0001 · π/180 = 6 371 008.8 · 1.745329e-6 = 11.119508 m
ONE_E4_DEG_M = 11.119508


def test_gps_implied_speed_acceleration_and_velocity_residual() -> None:
    msgs = [
        gpos(10.0, 1000, 47.0000, 8.0, vx=1000),  # flying north at 10 m/s (vx in cm/s)
        gpos(10.5, 2000, 47.0001, 8.0, vx=1000),  # +11.1195 m north in 1.0 s (dt from time_boot_ms)
        gpos(11.0, 3000, 47.0011, 8.0, vx=1000),  # +111.195 m in 1.0 s -> impossible jump
    ]
    f = window_features(msgs, CTX, 1)
    assert f["gps_max_speed"] == pytest.approx(10 * ONE_E4_DEG_M, rel=1e-5)  # 111.195 m/s
    # speeds 11.1195 then 111.195 m/s over 1 s -> 100.0756 m/s²
    assert f["gps_max_accel"] == pytest.approx(9 * ONE_E4_DEG_M, rel=1e-5)
    # predicted 10 m north per second; actual 111.195 m -> residual 101.195 m
    assert f["gps_max_residual"] == pytest.approx(10 * ONE_E4_DEG_M - 10, rel=1e-5)


def test_gps_east_distance_scales_with_cos_latitude_and_dt_falls_back_to_ts() -> None:
    # 0.0001° of longitude at 60° latitude = 11.119508 · cos 60° = 5.559754 m.
    # No time_boot_ms, so dt = 0.5 s from ts -> 11.119508 m/s.
    msgs = [gpos(10.0, None, 60.0, 8.0), gpos(10.5, None, 60.0, 8.0001)]
    f = window_features(msgs, CTX, 1)
    assert f["gps_max_speed"] == pytest.approx(ONE_E4_DEG_M, rel=1e-4)
    assert f["gps_max_residual"] == pytest.approx(ONE_E4_DEG_M / 2, rel=1e-4)  # 5.56 m, v = 0


def test_gps_ignores_other_systems_and_single_fixes() -> None:
    spoof = gpos(10.5, 2000, 48.0, 8.0)
    spoof = spoof.model_copy(update={"sys_id": 42})
    f = window_features([gpos(10.0, 1000, 47.0, 8.0), spoof], CTX, 1)
    assert (f["gps_max_speed"], f["gps_max_accel"], f["gps_max_residual"]) == (0, 0, 0)


def test_sliding_window_bounds_are_open_start_closed_end() -> None:
    sw = SlidingWindows(CTX)
    for ts in (0.75, 1.0, 1.5, 2.25):
        sw.add(msg(ts))
    # window (1.0, 2.0]: 0.75 and 1.0 are out (1.0 is the open start), 2.25 is in the future
    result = sw.compute(1, 2.0)
    assert result.n_messages == 1
    assert result.features["msg_rate"] == 1.0


def test_sliding_window_equals_direct_computation() -> None:
    msgs = [msg(10 + i * 0.05, seq=i, length=9 + i) for i in range(30)]
    sw = SlidingWindows(CTX)
    for m in msgs:
        sw.add(m)
    in_window = [m for m in msgs if 10.5 < m.ts <= 11.5]
    assert sw.compute(1, 11.5).features == window_features(in_window, CTX, 1)


def test_iter_windows_hops_every_100ms_per_drone() -> None:
    msgs = [msg(0.05), msg(0.15, seq=1), msg(0.17, drone_id=2), msg(0.25, seq=2)]
    out = [(r.drone_id, round(r.window_end, 3), r.n_messages) for r in iter_windows(msgs, CTX)]
    # end 0.1: drone 1 has 0.05; end 0.2: drone 1 has 0.05, 0.15 and drone 2 has 0.17;
    # end 0.3: drone 1 has all three, drone 2 still 0.17
    assert out == [(1, 0.1, 1), (1, 0.2, 2), (2, 0.2, 1), (1, 0.3, 3), (2, 0.3, 1)]


# ── window boundaries (ADR-0009) ─────────────────────────────────────────────────────────────
EPOCH = 1_764_806_400.0  # 2025-12-04 00:00 UTC: a double here resolves 2**-22 s (~2.4e-7 s)


def test_hop_end_is_the_exact_decimal_boundary() -> None:
    assert HOP_S == 0.1
    assert HOPS_PER_S == 10
    assert [hop_end(1), hop_end(11), hop_end(-3)] == [0.1, 1.1, -0.3]
    assert hop_end(17_648_064_001) == 1_764_806_400.1  # same double the literal parses to


@pytest.mark.parametrize(
    ("ts", "k"),
    [
        (0.0, 0),  # a window end itself belongs to that window
        (0.05, 1),
        (0.1, 1),
        (math.nextafter(0.1, 1.0), 2),  # one ulp past the boundary: the next window
        (0.3, 3),
        # One ulp past 1.7: times 10 rounds back to exactly 17.0, so ceil(ts * 10) alone says 17.
        (math.nextafter(1.7, math.inf), 18),
        (-0.05, 0),
        (-0.1, -1),
        (EPOCH, 17_648_064_000),
        (EPOCH + 0.05, 17_648_064_001),
    ],
)
def test_hop_index_is_the_first_window_that_contains_ts(ts: float, k: int) -> None:
    assert hop_index(ts) == k
    assert hop_end(k) >= ts > hop_end(k - 1)


def test_hop_index_at_epoch_magnitude_inverts_hop_end() -> None:
    k0 = hop_index(EPOCH)
    for k in range(k0, k0 + 50_000, 7):  # ~1.4 h of boundaries
        end = hop_end(k)
        assert hop_index(end) == k
        assert hop_index(math.nextafter(end, math.inf)) == k + 1
        assert hop_index(math.nextafter(end, -math.inf)) == k


def test_hop_index_rejects_a_non_positive_rate() -> None:
    with pytest.raises(ValueError, match="positive"):
        hop_index(1.0, 0)


def test_window_ends_do_not_drift_over_hours() -> None:
    """Two hours at epoch magnitude: every window end is exactly k / 10, for consecutive k.

    One message per second, each exactly on a window boundary, so every window holds exactly one
    message (the boundary message is in the window it ends, never in the next one's start).
    Adding 0.1 repeatedly (the old code) was already ~7 ms off by the end of this run.
    """
    k0 = hop_index(EPOCH)
    seconds = 2 * 3600
    msgs = [msg(hop_end(k0 + HOPS_PER_S * j), seq=j % 256) for j in range(seconds + 1)]
    windows = list(iter_windows(msgs, CTX))
    assert len(windows) == seconds * HOPS_PER_S + 1
    for i, w in enumerate(windows):
        assert w.window_end == hop_end(k0 + i)
        assert w.n_messages == 1
    assert windows[-1].window_end == EPOCH + seconds

    # The bug this guards against: float accumulation drifts linearly with the number of hops.
    acc = EPOCH
    for _ in range(seconds * HOPS_PER_S):
        acc = round(acc + HOP_S, 9)
    assert abs(acc - (EPOCH + seconds)) > 1e-3


def test_window_contents_are_exact_at_boundaries_far_from_the_start() -> None:
    """A message exactly on a boundary hours in is in the 10 windows ending at or after it."""
    k0 = hop_index(EPOCH)
    k_msg = k0 + 3 * 3600 * HOPS_PER_S + 7
    msgs = [msg(hop_end(k0)), msg(hop_end(k_msg), seq=1), msg(hop_end(k_msg) + 2.0, seq=2)]
    holding = [w for w in iter_windows(msgs, CTX) if any(m.seq == 1 for m in w.messages)]
    assert [w.window_end for w in holding] == [hop_end(k_msg + i) for i in range(10)]


def test_to_vector_follows_feature_names_order() -> None:
    f = {name: float(i) for i, name in enumerate(FEATURE_NAMES)}
    assert to_vector(f) == [float(i) for i in range(len(FEATURE_NAMES))]


# ── v3: physics residuals (ADR-0018) ──────────────────────────────────────────
def _att(roll: float, rate: float = 0.0) -> dict[str, float]:
    return {"roll": roll, "pitch": 0.0, "rollspeed": rate, "pitchspeed": 0.0}


def _residuals(msgs: list[MavMessage]) -> tuple[float, float, float]:
    f = window_features(msgs, CTX, 1)
    return f["baro_gps_alt_residual"], f["attitude_rate_residual"], f["battery_discharge_residual"]


def test_consistent_telemetry_has_no_physics_residual() -> None:
    msgs = [
        msg(0.1, msg_type="GLOBAL_POSITION_INT", payload={"alt": 520_000, "relative_alt": 20_000}),
        msg(0.2, msg_type="VFR_HUD", payload={"alt": 20.4, "throttle": 50}),
        msg(0.3, msg_type="ATTITUDE", payload=_att(0.10, 0.5)),
        msg(0.4, msg_type="ATTITUDE", payload=_att(0.15, 0.5)),
        msg(0.5, msg_type="SYS_STATUS", payload={"voltage_battery": 12_300}),
        msg(0.9, msg_type="SYS_STATUS", payload={"voltage_battery": 12_290}),
    ]
    alt, att, bat = _residuals(msgs)
    assert alt == pytest.approx(0.4)  # closer of AMSL (500 m away) and above-home (0.4 m)
    assert att == pytest.approx(0.0, abs=1e-9)
    assert bat == 0.0  # 10 mV/s, inside the throttle allowance


def test_injected_telemetry_next_to_real_telemetry_shows_up_as_residuals() -> None:
    fake = ATTACKER
    msgs = [
        msg(0.1, msg_type="GLOBAL_POSITION_INT", payload={"alt": 520_000, "relative_alt": 20_000}),
        msg(0.2, msg_type="VFR_HUD", payload={"alt": 120.0, "throttle": 10}, src=fake),
        msg(0.3, msg_type="ATTITUDE", payload=_att(0.0)),
        msg(0.4, msg_type="ATTITUDE", payload=_att(0.8), src=fake),
        msg(0.5, msg_type="SYS_STATUS", payload={"voltage_battery": 12_300}),
        msg(0.6, msg_type="SYS_STATUS", payload={"voltage_battery": 10_300}, src=fake),
    ]
    alt, att, bat = _residuals(msgs)
    assert alt == pytest.approx(100.0)
    assert att == pytest.approx(0.8)
    # 2,000 mV over a 1 s floor, minus 50 + 200 * 0.1 mV/s allowed at 10 % throttle
    assert bat == pytest.approx(2_000 - 70)


def test_physics_residuals_read_only_the_drones_own_sys_id_and_skip_far_pairs() -> None:
    msgs = [
        msg(0.1, msg_type="GLOBAL_POSITION_INT", payload={"alt": 520_000, "relative_alt": 20_000}),
        msg(0.2, sys_id=255, msg_type="VFR_HUD", payload={"alt": 120.0}, src=GCS),
        msg(0.3, msg_type="ATTITUDE", payload={"roll": 0.0, "pitch": 0.0}),  # no rates: skipped
        msg(0.4, msg_type="ATTITUDE", payload={"roll": 0.8, "pitch": 0.0}),
        msg(0.5, msg_type="SYS_STATUS", payload={"voltage_battery": 0}),  # 0 = unknown voltage
        msg(0.6, msg_type="SYS_STATUS", payload={"voltage_battery": 12_300}),
    ]
    assert _residuals(msgs) == (0.0, 0.0, 0.0)
