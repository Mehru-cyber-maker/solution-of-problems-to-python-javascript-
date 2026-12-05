"""Normal flight (FR-14): benign traffic for 3 drones, with legitimate hard negatives."""

from __future__ import annotations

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
