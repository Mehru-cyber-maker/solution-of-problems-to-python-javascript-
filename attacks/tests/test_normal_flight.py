"""Normal flight (FR-14): benign traffic for 3 drones, with legitimate hard negatives."""

from __future__ import annotations

import itertools
import math
import random

from attacks.config import AttackConfig, Role
from attacks.normal import normal_flight

CFG = AttackConfig(drones=3)


def _flight(seed: int = 1, duration: float = 6.0):  # type: ignore[no-untyped-def]
    return normal_flight(CFG, duration, random.Random(f"{seed}:normal"))


def test_covers_every_drone_and_is_ordered() -> None:
    sends = _flight()
    assert {s.target_sys_id for s in sends} == {1, 2, 3}
    assert [s.offset_s for s in sends] == sorted(s.offset_s for s in sends)


def test_includes_hard_negatives_from_the_gcs() -> None:
    notes = [s.note for s in _flight()]
    assert any(
        "hard negative" in n for n in notes
    ), "normal flight must contain legitimate hard negatives"
    # the three operator actions that look like attacks but are not
    joined = " ".join(notes)
    assert "SET_MODE" in joined
    assert "PARAM_REQUEST_LIST" in joined
    assert "MISSION_COUNT" in joined
    # hard negatives come from the GCS side; telemetry from the drone side
    gcs = [s for s in _flight() if s.role is Role.AS_GCS]
    drone = [s for s in _flight() if s.role is Role.AS_DRONE]
    assert gcs
    assert drone


def test_hard_negatives_are_sparse() -> None:
    # at most one legitimate command per drone of each kind, so they are not mistaken for flooding
    sends = _flight(duration=6.0)
    for kind in ("SET_MODE", "PARAM_REQUEST_LIST", "MISSION_COUNT"):
        per_kind = [s for s in sends if kind in s.note]
        assert len(per_kind) == CFG.drones


def test_reproducible_per_seed() -> None:
    a, b = _flight(5), _flight(5)
    assert [(s.offset_s, s.data) for s in a] == [(s.offset_s, s.data) for s in b]
    assert [(s.offset_s, s.data) for s in _flight(5)] != [(s.offset_s, s.data) for s in _flight(6)]


def test_every_sender_numbers_its_frames_in_send_order() -> None:
    """One sequence counter per sender, +1 per frame, as on a real PX4 / GCS link.

    The e2e harness plays this traffic live. Frames numbered per message kind made the drone's own
    sequence jump back and forth, which the detector reads as a second sender (Phase 9-2).
    """
    last: dict[tuple[int, int], int] = {}
    for s in _flight(duration=30.0):
        assert s.data[0] == 0xFD  # MAVLink 2: seq, sys_id, comp_id at bytes 4, 5, 6
        seq, sender = s.data[4], (s.data[5], s.data[6])
        if sender in last:
            assert seq == (last[sender] + 1) % 256, f"{sender}: {last[sender]} -> {seq}"
        last[sender] = seq
    assert set(last) == {(1, 1), (2, 1), (3, 1), (255, 190)}


def test_reported_gps_velocity_matches_the_flown_path() -> None:
    """vx/vy are the derivative of lat/lon, so normal flight has no GPS velocity residual.

    A fixed 5 m/s north velocity on a circular path left ~0.85 m of residual per fix, inside the
    range the GPS-tampering signal uses (Phase 9-2).
    """
    from pymavlink.dialects.v20 import common as mavlink

    parser = mavlink.MAVLink(None)
    fixes = []
    for s in _flight(duration=30.0):
        if s.role is Role.AS_DRONE and s.target_sys_id == 1:
            msg = parser.decode(bytearray(s.data))
            if msg.get_type() == "GLOBAL_POSITION_INT":
                fixes.append(msg)
    assert len(fixes) > 100
    worst = 0.0
    for a, b in itertools.pairwise(fixes):
        dt = (b.time_boot_ms - a.time_boot_ms) / 1000
        north = 6_371_008.8 * math.radians((b.lat - a.lat) * 1e-7)
        coslat = math.cos(math.radians(a.lat * 1e-7))
        east = 6_371_008.8 * math.radians((b.lon - a.lon) * 1e-7) * coslat
        worst = max(worst, math.hypot(north - a.vx / 100 * dt, east - a.vy / 100 * dt))
    assert worst < 0.05, f"position and velocity disagree by {worst:.3f} m"
