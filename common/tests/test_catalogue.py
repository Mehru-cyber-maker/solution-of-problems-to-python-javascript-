"""The Drone Anatomy component catalogue (components.yaml, docs/drone-anatomy.md §9 acceptance)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from dronenet_common import AttackType, Severity
from dronenet_common.catalogue import (
    FEATURE_COMPONENTS,
    SEVERITY_WEIGHT,
    load_catalogue,
    scenario_id,
    shap_by_component,
)
from dronenet_common.features import FEATURE_NAMES
from dronenet_common.physics import PHYSICS_RESIDUALS

ROOT = Path(__file__).resolve().parents[2]
SPEC = (ROOT / "docs" / "drone-anatomy.md").read_text("utf-8")
COMPONENT_ORDER = (
    "cmp_fc",
    "cmp_gnss",
    "cmp_imu",
    "cmp_mag",
    "cmp_baro",
    "cmp_telemetry",
    "cmp_rc",
    "cmp_esc",
    "cmp_battery",
    "cmp_companion",
    "cmp_payload",
    "cmp_mission",
)
# Anything that would let a reader run or build an attack: shell commands, scenario paths, tooling.
COMMANDISH = re.compile(r"python -m|scenarios/|\.yaml|hackrf|gnss-sdr|gps-sdr-sim|sdr\b|--", re.I)


def test_loads_and_matches_the_spec() -> None:
    cat = load_catalogue()
    assert cat.ids == COMPONENT_ORDER
    spec_components = re.findall(r"^### 3\.\d+ .* — `(cmp_[a-z]+)`$", SPEC, re.M)
    assert tuple(spec_components) == COMPONENT_ORDER
    spec_threats = set(re.findall(r"^\| (T-[A-Z]+-\d{2}) \|", SPEC, re.M))
    ours = {t.threat_id for _, t in cat.threats()}
    assert ours == spec_threats
    assert len(ours) == 25


def test_threats_belong_to_their_component() -> None:
    prefix = {
        "cmp_fc": "FC",
        "cmp_gnss": "GNSS",
        "cmp_imu": "IMU",
        "cmp_mag": "MAG",
        "cmp_baro": "BARO",
        "cmp_telemetry": "TEL",
        "cmp_rc": "RC",
        "cmp_esc": "ESC",
        "cmp_battery": "BAT",
        "cmp_companion": "CC",
        "cmp_payload": "PAY",
        "cmp_mission": "MIS",
    }
    for comp, threat in load_catalogue().threats():
        assert threat.threat_id.startswith(f"T-{prefix[comp.id]}-"), threat.threat_id


def test_severity_and_likelihood_match_the_spec() -> None:
    for _, t in load_catalogue().threats():
        row = re.search(rf"^\| {t.threat_id} \|[^|]*\| ([IV]+) / ([A-E]) \|", SPEC, re.M)
        assert row is not None, t.threat_id
        assert (t.severity.value, t.likelihood.value) == row.groups(), t.threat_id


def test_simulated_threats_have_an_existing_scenario_of_the_same_attack_type() -> None:
    import yaml

    for _, t in load_catalogue().threats():
        if not t.simulated:
            continue
        assert t.scenario is not None
        path = ROOT / t.scenario
        assert path.is_file(), t.scenario
        scenario = yaml.safe_load(path.read_text("utf-8"))
        assert scenario["scenario_id"] == scenario_id(t.scenario)
        assert {p["attack_type"] for p in scenario["phases"]} == {t.attack_type.value}


def test_documented_only_threats_expose_no_scenario_command_or_tooling() -> None:
    documented = [t for _, t in load_catalogue().threats() if not t.simulated]
    assert len(documented) == 10
    for t in documented:
        assert t.scenario is None, t.threat_id
        assert t.attack_type is None, t.threat_id
        assert t.background, f"{t.threat_id}: documented-only threats explain themselves"
        assert not t.detection.features, t.threat_id
        assert not t.detection.rules, t.threat_id
        assert not t.detection.models, t.threat_id
        texts = [t.name, t.background, t.detection.summary or "", *(m.text for m in t.mitigations)]
        for text in texts:
            assert not COMMANDISH.search(text), f"{t.threat_id}: {text!r}"


def test_every_attack_type_is_demonstrated() -> None:
    simulated = {t.attack_type for _, t in load_catalogue().threats() if t.simulated}
    assert simulated == set(AttackType) - {AttackType.NORMAL}


def test_detection_cites_real_features() -> None:
    known = set(FEATURE_NAMES) | set(PHYSICS_RESIDUALS)
    for _, t in load_catalogue().threats():
        assert set(t.detection.features) <= known, (t.threat_id, t.detection.features)
        assert set(t.detection.models) <= {"xgboost", "iforest"}, t.threat_id


def test_only_sentinel_controls_are_marked_active() -> None:
    for _, t in load_catalogue().threats():
        for m in t.mitigations:
            if m.active:
                assert m.layer in ("detect", "respond"), (t.threat_id, m.text)
            if "signing" in m.text.lower():
                assert (
                    not m.active
                ), "PX4 ships with signing off; it is not active in this deployment"


def test_scenarios_and_severity_weights() -> None:
    cat = load_catalogue()
    assert cat.scenarios()["gps_tampering"] == "scenarios/gps_tampering.yaml"
    assert len(cat.scenarios()) == 15
    assert (
        cat.severity_weight("cmp_fc", "command_injection") == SEVERITY_WEIGHT[Severity.CATASTROPHIC]
    )
    assert cat.severity_weight("cmp_payload", "command_injection") == 0.5
    assert cat.severity_weight("cmp_gnss", "flooding") == 0.75  # no such threat: severity II
    assert cat.get("cmp_nope") is None


@pytest.mark.parametrize("cid", COMPONENT_ORDER)
def test_camera_looks_at_the_part_from_outside(cid: str) -> None:
    comp = load_catalogue().get(cid)
    assert comp is not None
    dist = sum((p - t) ** 2 for p, t in zip(comp.camera.position, comp.camera.target, strict=True))
    assert 0.3 < dist**0.5 < 1.5


def test_every_feature_and_residual_is_tagged_with_real_components() -> None:
    assert set(FEATURE_COMPONENTS) == set(FEATURE_NAMES) | set(PHYSICS_RESIDUALS)
    ids = set(load_catalogue().ids)
    for feature, tags in FEATURE_COMPONENTS.items():
        assert tags, feature
        assert set(tags) <= ids, feature


def test_shap_is_split_equally_across_a_features_components() -> None:
    grouped = shap_by_component(
        [("unknown_sys_id_count", 0.6), ("gps_max_speed", -0.2), ("not_a_feature", 9.0)]
    )
    assert grouped == pytest.approx({"cmp_fc": 0.3, "cmp_telemetry": 0.3, "cmp_gnss": 0.2})
    assert list(grouped)[-1] == "cmp_gnss"  # largest first
    assert shap_by_component([]) == {}


def test_free_text_lists_were_not_split_on_commas() -> None:
    # YAML flow lists split on commas, so an unquoted "(A, B)" becomes two broken items.
    for c in load_catalogue():
        texts = [*c.hardware, *c.mavlink_in, *c.mavlink_out]
        for t in c.threats:
            texts += [*t.references, *t.mavlink_messages, *t.impact_tags]
        for text in texts:
            assert text.count("(") == text.count(")"), f"{c.id}: {text!r}"
