"""Reproducibility (FR-13, M-16): a seed fixes the bytes; the dataset matrix fixes its hash."""

from __future__ import annotations

import random

from attacks.config import AttackConfig
from attacks.dataset import build_scenarios, dataset_hash
from attacks.generators import generate, resolve_phase
from attacks.scenarios import AttackerSpec, PhaseSpec
from dronenet_common import AttackType

CFG = AttackConfig()


def _packets(seed: int, rate: float = 20.0):  # type: ignore[no-untyped-def]
    phase = PhaseSpec(
        attack_type=AttackType.FLOODING,
        duration_s=1.0,
        target_sys_id=1,
        attacker=AttackerSpec(sys_id=42, port=14999),
        rate_hz=rate,
    )
    return generate(resolve_phase(phase, CFG, "127.0.0.1"), random.Random(f"{seed}:0:flooding"))


def test_same_seed_gives_identical_packets() -> None:
    a, b = _packets(1), _packets(1)
    assert [p.data for p in a] == [p.data for p in b]
    assert [p.offset_s for p in a] == [p.offset_s for p in b]


def test_different_seed_changes_the_timing() -> None:
    assert [p.offset_s for p in _packets(1)] != [p.offset_s for p in _packets(2)]


def test_dataset_hash_is_stable_and_seed_sensitive() -> None:
    h1 = dataset_hash(build_scenarios(CFG, [1, 2, 3]))
    h2 = dataset_hash(build_scenarios(CFG, [1, 2, 3]))
    h3 = dataset_hash(build_scenarios(CFG, [1, 2, 4]))
    assert h1 == h2
    assert h1 != h3


def test_matrix_size_is_types_times_params_times_seeds() -> None:
    scenarios = build_scenarios(CFG, [1, 2, 3])
    assert len(scenarios) == 8 * 3 * 3  # 8 attack types x 3 param sets x 3 seeds
    assert len({s.scenario_id for s in scenarios}) == len(scenarios)
