"""Contract tests: contracts/*.schema.json (source of truth) and the Pydantic models must agree.

1. Every example in contracts/examples validates against its schema AND its model, and round-trips.
2. Invalid data is rejected by BOTH the schema and the model.
3. Rules JSON Schema cannot express (NaN, IP syntax, expiry order) are enforced by the models.
4. Field names, required fields and enum values are identical in schema and model (no drift).
"""

from __future__ import annotations

import copy
import json
import types
import typing
from collections.abc import Callable
from enum import Enum
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel
from pydantic import ValidationError as PydanticError

from dronenet_common import CONTRACT_MODELS
from dronenet_common.enums import SCHEMA_ENUMS
from dronenet_common.schemas import (
    ValidationError,
    contracts_dir,
    load_schema,
    validate,
)

CONTRACTS = contracts_dir()
EXAMPLES = CONTRACTS / "examples"


def example(name: str) -> dict[str, Any]:
    return json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8"))


# ── 1. Inventory and valid examples ─────────────────────────────────────────────
def test_every_schema_has_a_model_and_an_example() -> None:
    schemas = {p.name.removesuffix(".schema.json") for p in CONTRACTS.glob("*.schema.json")}
    examples = {p.stem for p in EXAMPLES.glob("*.json")}
    assert schemas - {"defs"} == set(CONTRACT_MODELS)
    assert examples == set(CONTRACT_MODELS)


@pytest.mark.parametrize("name", sorted(CONTRACT_MODELS))
def test_example_is_valid_for_schema_and_model(name: str) -> None:
    data = example(name)
    validate(name, data)
    model = CONTRACT_MODELS[name].model_validate(data)
    dumped = model.to_json_dict()
    validate(name, dumped)  # model output is schema-valid
    assert CONTRACT_MODELS[name].model_validate(dumped) == model  # lossless round trip
    json.dumps(dumped, allow_nan=False)  # plain JSON


def test_versioned_examples_carry_schema_version_1() -> None:
    for name in CONTRACT_MODELS:
        if name != "ws_frame":
            assert example(name)["schema_version"] == 1, name


# ── 2. Invalid data: both schema and model must reject ──────────────────────────
def setv(path: str, value: Any) -> Callable[[dict[str, Any]], None]:
    def apply(d: dict[str, Any]) -> None:
        *parents, last = path.split(".")
        for p in parents:
            d = d[int(p)] if isinstance(d, list) else d[p]
        if isinstance(d, list):
            d[int(last)] = value
        else:
            d[last] = value

    return apply


def delete(path: str) -> Callable[[dict[str, Any]], None]:
    def apply(d: dict[str, Any]) -> None:
        *parents, last = path.split(".")
        for p in parents:
            d = d[int(p)] if isinstance(d, list) else d[p]
        del d[last]

    return apply


INVALID: list[tuple[str, str, Callable[[dict[str, Any]], None]]] = [
    # mav_message
    ("mav_message", "schema_version 2", setv("schema_version", 2)),
    ("mav_message", "schema_version missing", delete("schema_version")),
    ("mav_message", "unknown field", setv("foo", 1)),
    ("mav_message", "direction not in enum", setv("direction", "sideways")),
    ("mav_message", "sys_id > 255", setv("sys_id", 256)),
    ("mav_message", "drone_id missing", delete("drone_id")),
    ("mav_message", "drone_id 0", setv("drone_id", 0)),
    ("mav_message", "negative port", setv("src_port", -1)),
    ("mav_message", "msg_type lowercase", setv("msg_type", "heartbeat")),
    ("mav_message", "raw_hex uppercase", setv("raw_hex", "FD09")),
    ("mav_message", "raw_hex odd length", setv("raw_hex", "fd0")),
    ("mav_message", "payload not an object", setv("payload", [1, 2])),
    ("mav_message", "ts as string", setv("ts", "2026-12-03T10:00:00Z")),
    ("mav_message", "negative ts", setv("ts", -1.0)),
    ("mav_message", "signed as string", setv("signed", "no")),
    ("mav_message", "sys_id as string", setv("sys_id", "1")),
    ("mav_message", "seq as float", setv("seq", 4.5)),
    ("alert", "score as string", setv("score", "0.9")),
    ("component", "simulated as int", setv("threats.0.simulated", 1)),
    ("ws_frame", "dropped as string", setv("dropped", "0")),
    # alert
    ("alert", "attack_type not in enum", setv("attack_type", "sql_injection")),
    ("alert", "score > 1", setv("score", 1.5)),
    ("alert", "no evidence", setv("evidence_msg_ids", [])),
    ("alert", "evidence id not a stream id", setv("evidence_msg_ids", ["msg-1"])),
    ("alert", "duplicate evidence", setv("evidence_msg_ids", ["1-0", "1-0"])),
    ("alert", "bad component id", setv("affected_components", ["gnss"])),
    ("alert", "status not in enum", setv("status", "closed")),
    ("alert", "shap pair of 3", setv("shap_top_features", [["f", 0.1, 2]])),
    ("alert", "shap value as string", setv("shap_top_features", [["f", "high"]])),
    ("alert", "alert_id not a uuid", setv("alert_id", "alert-1")),
    ("alert", "model_version empty", setv("model_version", "")),
    ("alert", "affected_components missing", delete("affected_components")),
    # label
    ("label", "phase not in enum", setv("phase", "middle")),
    ("label", "attacker without sys_id", delete("attacker.sys_id")),
    ("label", "attacker extra field", setv("attacker.mac", "aa:bb")),
    ("label", "scenario_id with spaces", setv("scenario_id", "Inj 001")),
    # control
    ("control", "action not in enum", setv("action", "delete_drone")),
    ("control", "match without src_port", delete("match.src_port")),
    ("control", "approval_id missing", delete("approval_id")),
    # detection_settings
    ("detection_settings", "threshold > 1", setv("xgb_threshold", 1.5)),
    ("detection_settings", "threshold as string", setv("iforest_threshold", "0.6")),
    ("detection_settings", "negative attack threshold", setv("attack_thresholds.replay", -0.1)),
    ("detection_settings", "attack type missing", delete("attack_thresholds.flooding")),
    ("detection_settings", "unknown attack type", setv("attack_thresholds.normal", 0.5)),
    ("detection_settings", "rule switch as int", setv("rules.sysid_two_endpoints", 1)),
    ("detection_settings", "unknown rule", setv("rules.new_rule", True)),
    ("detection_settings", "rules missing", delete("rules")),
    ("detection_settings", "xgb_threshold missing (snapshots are full)", delete("xgb_threshold")),
    # agent_step
    ("agent_step", "kind not in enum", setv("kind", "chat")),
    ("agent_step", "mode not in enum", setv("mode", "autonomous")),
    ("agent_step", "empty summary", setv("summary", "")),
    ("agent_step", "node not snake_case", setv("node", "Decide")),
    ("agent_step", "negative seq", setv("seq", -1)),
    # component
    ("component", "bad component id", setv("id", "gnss")),
    ("component", "camera vec of 2", setv("camera.position", [0.1, 0.2])),
    ("component", "mavlink ref without id", setv("mavlink_out", ["GPS_RAW_INT"])),
    ("component", "severity V", setv("threats.0.severity", "V")),
    ("component", "likelihood F", setv("threats.0.likelihood", "F")),
    (
        "component",
        "mitigation layer not in enum",
        setv("threats.0.mitigations.0.layer", "deter"),
    ),
    ("component", "no impact tags", setv("threats.0.impact_tags", [])),
    ("component", "bad threat id", setv("threats.0.threat_id", "GNSS-01")),
    ("component", "simulated without scenario", setv("threats.0.scenario", None)),
    ("component", "simulated without attack_type", setv("threats.0.attack_type", None)),
    ("component", "simulated as normal", setv("threats.0.attack_type", "normal")),
    (
        "component",
        "scenario outside scenarios/",
        setv("threats.0.scenario", "other/x.yaml"),
    ),
    (
        "component",
        "documented-only threat with a scenario",
        setv("threats.1.scenario", "scenarios/gnss_rf.yaml"),
    ),
    (
        "component",
        "documented-only threat with an attack_type",
        setv("threats.1.attack_type", "gps_tampering"),
    ),
    # ws_frame
    ("ws_frame", "type not batch", setv("type", "single")),
    ("ws_frame", "negative dropped", setv("dropped", -1)),
    ("ws_frame", "message without stream id", delete("messages.0.id")),
    (
        "ws_frame",
        "embedded message invalid",
        setv("messages.0.msg.direction", "sideways"),
    ),
    ("ws_frame", "embedded alert invalid", setv("alerts", [{"schema_version": 1}])),
]


@pytest.mark.parametrize(
    ("name", "mutate"),
    [(n, m) for n, _, m in INVALID],
    ids=[f"{n}: {why}" for n, why, _ in INVALID],
)
def test_invalid_data_is_rejected_by_schema_and_model(
    name: str, mutate: Callable[[dict[str, Any]], None]
) -> None:
    data = copy.deepcopy(example(name))
    mutate(data)
    with pytest.raises(ValidationError):
        validate(name, data)
    with pytest.raises(PydanticError):
        CONTRACT_MODELS[name].model_validate(data)


# ── 3. Rules only the models can enforce ────────────────────────────────────────
MODEL_ONLY: list[tuple[str, str, Callable[[dict[str, Any]], None]]] = [
    ("mav_message", "NaN in payload", setv("payload.custom_mode", float("nan"))),
    ("mav_message", "Inf in payload", setv("payload.custom_mode", float("inf"))),
    ("mav_message", "bytes in payload", setv("payload.custom_mode", b"\x01")),
    ("mav_message", "NaN ts", setv("ts", float("nan"))),
    ("mav_message", "src_ip not an IP", setv("src_ip", "drone.local")),
    ("label", "attacker ip not an IP", setv("attacker.ip", "999.1.1.1")),
    ("control", "expires_at not after ts", setv("expires_at", 1732874400.0)),
    ("agent_step", "NaN inside data", setv("data.confidence", float("nan"))),
]


@pytest.mark.parametrize(
    ("name", "mutate"),
    [(n, m) for n, _, m in MODEL_ONLY],
    ids=[f"{n}: {why}" for n, why, _ in MODEL_ONLY],
)
def test_model_enforces_rules_json_schema_cannot(
    name: str, mutate: Callable[[dict[str, Any]], None]
) -> None:
    data = copy.deepcopy(example(name))
    mutate(data)
    with pytest.raises(PydanticError):
        CONTRACT_MODELS[name].model_validate(data)


def test_ipv6_and_null_raw_hex_are_accepted() -> None:
    data = example("mav_message") | {"src_ip": "::1", "raw_hex": None}
    validate("mav_message", data)
    CONTRACT_MODELS["mav_message"].model_validate(data)


def test_models_are_immutable() -> None:
    alert = CONTRACT_MODELS["alert"].model_validate(example("alert"))
    with pytest.raises(PydanticError):
        alert.score = 0.1  # type: ignore[misc]


# ── 4. Schema <-> model parity (catches drift when one side changes) ───────────
def test_enum_values_match_defs_schema() -> None:
    defs = load_schema("defs")["$defs"]
    schema_enums = {name: set(node["enum"]) for name, node in defs.items() if "enum" in node}
    assert set(schema_enums) == set(SCHEMA_ENUMS)
    for name, enum_cls in SCHEMA_ENUMS.items():
        assert schema_enums[name] == {e.value for e in enum_cls}, name


def _deref(node: dict[str, Any], file: str) -> tuple[dict[str, Any], str]:
    while "$ref" in node:
        ref_file, _, pointer = node["$ref"].partition("#")
        file = ref_file or file
        doc: Any = json.loads((CONTRACTS / file).read_text(encoding="utf-8"))
        for part in filter(None, pointer.split("/")):
            doc = doc[part]
        node = doc
    return node, file


def _strip(annotation: Any) -> Any:
    """Remove Annotated[...] and Optional[...] wrappers."""
    while True:
        if typing.get_origin(annotation) is typing.Annotated:
            annotation = typing.get_args(annotation)[0]
            continue
        if isinstance(annotation, types.UnionType) or typing.get_origin(annotation) is typing.Union:
            args = [a for a in typing.get_args(annotation) if a is not type(None)]
            if len(args) == 1:
                annotation = args[0]
                continue
        return annotation


def _enum_values(node: dict[str, Any], file: str) -> set[str]:
    node, file = _deref(node, file)
    if "enum" in node:
        return set(node["enum"])
    for branch in node.get("anyOf", []):
        values = _enum_values(branch, file)
        if values:
            return values
    return set()


def _check_field(node: dict[str, Any], file: str, annotation: Any, path: str) -> None:
    node, file = _deref(node, file)
    inner = _strip(annotation)
    if isinstance(inner, type) and issubclass(inner, BaseModel):
        _check_object(node, file, inner, path)
    elif typing.get_origin(inner) is list:
        _check_field(node["items"], file, typing.get_args(inner)[0], f"{path}[]")
    elif isinstance(inner, type) and issubclass(inner, Enum):
        assert _enum_values(node, file) == {e.value for e in inner}, path


def _check_object(node: dict[str, Any], file: str, model: type[BaseModel], path: str) -> None:
    node, file = _deref(node, file)
    props = node["properties"]
    assert set(props) == set(model.model_fields), f"{path}: field names differ"
    required = {n for n, f in model.model_fields.items() if f.is_required()}
    assert set(node.get("required", [])) == required, f"{path}: required fields differ"
    assert node.get("additionalProperties") is False, f"{path}: schema must forbid extra fields"
    for name, field in model.model_fields.items():
        _check_field(props[name], file, field.annotation, f"{path}.{name}")


@pytest.mark.parametrize("name", sorted(CONTRACT_MODELS))
def test_schema_and_model_have_same_fields_required_and_enums(name: str) -> None:
    file = f"{name}.schema.json"
    _check_object(load_schema(name), file, CONTRACT_MODELS[name], name)


def test_contracts_dir_env_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    contracts_dir.cache_clear()
    try:
        monkeypatch.setenv("DRONENET_CONTRACTS_DIR", str(tmp_path))
        with pytest.raises(FileNotFoundError):
            contracts_dir()
        monkeypatch.setenv("DRONENET_CONTRACTS_DIR", str(CONTRACTS))
        assert contracts_dir() == CONTRACTS
    finally:
        contracts_dir.cache_clear()


def test_detection_settings_cover_every_attack_type_but_normal() -> None:
    from dronenet_common import AttackThresholds, AttackType

    assert set(AttackThresholds.model_fields) == {t.value for t in AttackType} - {"normal"}
    props = load_schema("detection_settings")["properties"]["attack_thresholds"]["properties"]
    assert set(props) == set(AttackThresholds.model_fields)


def test_label_first_malicious_ts_is_optional_and_left_out_when_unset() -> None:
    """ADR-0017: start labels may say when the attack's signal begins; older labels stay valid."""
    from dronenet_common import Label

    data = example("label")
    assert "first_malicious_ts" not in data  # an existing label: still valid, unchanged on output
    assert "first_malicious_ts" not in Label.model_validate(data).to_json_dict()
    timed = {**data, "first_malicious_ts": data["ts"] + 0.5}
    validate("label", timed)
    assert Label.model_validate(timed).to_json_dict()["first_malicious_ts"] == data["ts"] + 0.5
    validate("label", {**data, "first_malicious_ts": None})
    for bad in (-1.0, "soon"):
        with pytest.raises(ValidationError):
            validate("label", {**data, "first_malicious_ts": bad})
        with pytest.raises(PydanticError):
            Label.model_validate({**data, "first_malicious_ts": bad})
