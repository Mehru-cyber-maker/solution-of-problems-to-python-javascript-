"""attack_type -> affected_components mapping (docs/drone-anatomy.md §5, ADR-0002)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from tests.conftest import msg

from dronenet_common import AttackType
from ml.components import BASE, COMPONENT_IDS, affected_components

ROOT = Path(__file__).resolve().parents[2]


def test_component_ids_match_the_anatomy_document_and_contract() -> None:
    doc = (ROOT / "docs" / "drone-anatomy.md").read_text(encoding="utf-8")
    in_doc = set(re.findall(r"^### 3\.\d+ .* — `(cmp_[a-z0-9_]+)`", doc, flags=re.M))
    assert in_doc == set(COMPONENT_IDS)
    assert all(re.fullmatch(r"cmp_[a-z0-9_]+", c) for c in COMPONENT_IDS)


def test_every_attack_type_is_mapped() -> None:
    assert set(BASE) == set(AttackType)


@pytest.mark.parametrize(
    ("atype", "expected"),
    [
        ("replay", ["cmp_fc", "cmp_telemetry"]),
        ("flooding", ["cmp_telemetry"]),
        ("spoofed_sysid", ["cmp_telemetry", "cmp_companion"]),
        ("gps_tampering", ["cmp_gnss"]),
        ("param_tampering", ["cmp_fc", "cmp_mission"]),
        ("mission_tampering", ["cmp_mission"]),
        ("normal", []),
    ],
)
def test_fixed_mappings(atype: str, expected: list[str]) -> None:
    assert affected_components(atype) == expected


def test_command_injection_is_refined_by_the_evidence() -> None:
    def ci(*ev):  # type: ignore[no-untyped-def]
        return affected_components(AttackType.COMMAND_INJECTION, ev)

    assert ci(msg(1.0, msg_type="COMMAND_LONG", payload={"command": 209})) == ["cmp_esc"]
    assert ci(msg(1.0, msg_type="RC_CHANNELS_OVERRIDE")) == ["cmp_rc"]
    assert ci(msg(1.0, msg_type="COMMAND_LONG", payload={"command": 1000})) == ["cmp_payload"]
    assert ci(msg(1.0, msg_type="COMMAND_LONG", comp_id=191, payload={"command": 400})) == [
        "cmp_companion"
    ]
    assert ci(msg(1.0, msg_type="COMMAND_LONG", payload={"command": 400})) == ["cmp_fc"]
    assert ci() == ["cmp_fc"]


def test_telemetry_tampering_is_refined_by_message_type() -> None:
    def tt(*types: str) -> list[str]:
        return affected_components(
            AttackType.TELEMETRY_TAMPERING, [msg(1.0, msg_type=t) for t in types]
        )

    assert tt("ATTITUDE") == ["cmp_imu"]
    assert tt("VFR_HUD") == ["cmp_baro"]
    assert tt("BATTERY_STATUS") == ["cmp_battery"]
    assert tt("ATTITUDE", "VFR_HUD") == ["cmp_imu", "cmp_baro"]
    assert tt("HEARTBEAT") == ["cmp_imu", "cmp_baro", "cmp_battery"]


def test_component_ids_and_rules_match_the_catalogue() -> None:
    from dronenet_common.catalogue import load_catalogue
    from ml.rules import RULE_NAMES

    cat = load_catalogue()
    assert cat.ids == COMPONENT_IDS
    rules = {r for _, t in cat.threats() for r in t.detection.rules}
    assert rules <= set(RULE_NAMES)
    assert "telemetry_physics" in rules
