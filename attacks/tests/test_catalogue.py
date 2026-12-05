"""The Drone Anatomy catalogue's demo scenarios are safe to run (docs/drone-anatomy.md §9).

Every simulated threat names a scenario file that the attack CLI accepts, of the threat's attack
type, within the rate and duration limits, aimed at the configured local target - which the
localhost guard accepts. Documented-only threats have no scenario (checked in common/ too).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from attacks import guard
from attacks.config import AttackConfig
from attacks.scenarios import load_scenario
from dronenet_common.catalogue import load_catalogue

ROOT = Path(__file__).resolve().parents[2]
SIMULATED = [(c.id, t) for c, t in load_catalogue().threats() if t.simulated]


@pytest.mark.parametrize(
    ("component", "threat"), SIMULATED, ids=lambda v: getattr(v, "threat_id", v)
)
def test_demo_scenario_is_valid_limited_and_local(component: str, threat) -> None:  # type: ignore[no-untyped-def]
    assert threat.scenario is not None
    scenario = load_scenario(ROOT / threat.scenario)
    cfg = AttackConfig()
    for phase in scenario.phases:
        assert phase.attack_type == threat.attack_type, (component, threat.threat_id)
        assert phase.duration_s <= cfg.max_duration_s
        assert (phase.rate_hz or 0) <= cfg.max_rate_hz
    # The scenario file carries no host: the CLI aims at the configured target, and the guard must
    # accept it (and refuses anything outside 127.0.0.0/8, ::1 and the compose subnet).
    assert guard.check_target(cfg.host)
    with pytest.raises(guard.TargetNotAllowedError):
        guard.check_target("8.8.8.8")


def test_documented_only_threats_have_no_scenario() -> None:
    documented = [t for _, t in load_catalogue().threats() if not t.simulated]
    assert documented
    assert all(t.scenario is None for t in documented)
