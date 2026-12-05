"""Pydantic v2 models for every data contract.

The JSON Schemas in ``contracts/`` are the source of truth; these models must accept exactly the
same data (tests/test_contracts.py checks examples, invalid cases, field names, required fields and
enums). Serialise with ``model.to_json_dict()`` so the output is plain JSON that validates against
the schema.
"""

from __future__ import annotations

import ipaddress
import math
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    Strict,
    StringConstraints,
    model_validator,
)

from dronenet_common.enums import (
    AgentMode,
    AgentStepKind,
    AlertStatus,
    AttackType,
    ControlAction,
    Direction,
    ImpactTag,
    LabelPhase,
    Likelihood,
    MitigationLayer,
    Severity,
)

SCHEMA_VERSION: Literal[1] = 1


# ── Shared field types (mirror contracts/defs.schema.json) ──────────────────────
def _check_ip(value: str) -> str:
    ipaddress.ip_address(value)  # raises ValueError for anything that is not IPv4/IPv6
    return value


def _check_json(value: Any, path: str = "$") -> Any:
    """Reject values that are not plain JSON, including NaN/Inf (contract: encode them as null)."""
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{path}: NaN/Inf is not allowed, encode it as null")
        return value
    if isinstance(value, list | tuple):
        return [_check_json(v, f"{path}[{i}]") for i, v in enumerate(value)]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            if not isinstance(k, str):
                raise ValueError(f"{path}: object keys must be strings")
            out[k] = _check_json(v, f"{path}.{k}")
        return out
    if isinstance(value, bytes | bytearray):
        raise ValueError(f"{path}: bytes must be encoded as a hex string")
    raise ValueError(f"{path}: {type(value).__name__} is not JSON")


def _unique(values: list[Any]) -> list[Any]:
    if len(set(values)) != len(values):
        raise ValueError("items must be unique")
    return values


# Numbers and booleans are strict: "42" or "no" must be rejected, exactly like the JSON Schema does.
Num = Annotated[float, Strict(), Field(allow_inf_nan=False)]
Ts = Annotated[float, Strict(), Field(ge=0, allow_inf_nan=False)]
UInt8 = Annotated[int, Strict(), Field(ge=0, le=255)]
MavId = UInt8
Port = Annotated[int, Strict(), Field(ge=0, le=65535)]
Count = Annotated[int, Strict(), Field(ge=0)]
Bool = Annotated[bool, Strict()]
IpStr = Annotated[str, StringConstraints(min_length=2, max_length=45), AfterValidator(_check_ip)]
StreamId = Annotated[str, StringConstraints(pattern=r"^[0-9]+-[0-9]+$")]
ComponentId = Annotated[str, StringConstraints(pattern=r"^cmp_[a-z0-9_]+$")]
MavlinkRef = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9_]+ \([0-9]+\)$")]
JsonObject = Annotated[dict[str, Any], AfterValidator(_check_json)]
Vec3 = tuple[Num, Num, Num]


class Contract(BaseModel):
    """Base for every contract: unknown fields are rejected, NaN/Inf floats are rejected."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)

    def to_json_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class VersionedContract(Contract):
    """Stream entries and catalogue entries carry schema_version (required, like in the schema)."""

    schema_version: Literal[1]


# ── mav:messages ────────────────────────────────────────────────────────────────
class MavMessage(VersionedContract):
    """One decoded MAVLink frame. Its ID is the Redis stream entry ID, not a field."""

    ts: Ts
    # sys_id of the drone whose proxied link carried the frame (ADR-0003).
    drone_id: Annotated[int, Strict(), Field(ge=1, le=255)]
    src_ip: IpStr
    src_port: Port
    dst_port: Port
    sys_id: MavId
    comp_id: MavId
    seq: UInt8
    msg_id: Annotated[int, Strict(), Field(ge=0, le=16_777_215)]
    msg_type: Annotated[str, StringConstraints(pattern=r"^[A-Z0-9_]+$")]
    length: UInt8
    signed: Bool
    payload: JsonObject
    direction: Direction
    raw_hex: Annotated[str, StringConstraints(pattern=r"^([0-9a-f]{2})+$")] | None = None


# ── mav:alerts ──────────────────────────────────────────────────────────────────
class Alert(VersionedContract):
    alert_id: UUID
    ts: Ts
    drone_id: MavId
    attack_type: AttackType
    score: Annotated[float, Strict(), Field(ge=0, le=1, allow_inf_nan=False)]
    evidence_msg_ids: Annotated[list[StreamId], Field(min_length=1), AfterValidator(_unique)]
    shap_top_features: list[tuple[Annotated[str, StringConstraints(min_length=1)], Num]]
    model_version: Annotated[str, StringConstraints(min_length=1)]
    affected_components: Annotated[list[ComponentId], AfterValidator(_unique)]
    status: AlertStatus


# ── mav:labels ──────────────────────────────────────────────────────────────────
class Attacker(Contract):
    ip: IpStr
    port: Port
    sys_id: MavId


class Label(VersionedContract):
    label_id: UUID
    scenario_id: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]*$")]
    run_id: UUID
    attack_type: AttackType
    phase: LabelPhase
    ts: Ts
    target_sys_id: MavId
    attacker: Attacker
    params: JsonObject
    # ADR-0017, start labels only: when the attack's signal begins (a replay's first repeat).
    first_malicious_ts: Ts | None = None

    def to_json_dict(self) -> dict[str, Any]:
        out = super().to_json_dict()
        if out.get("first_malicious_ts") is None:  # unset: labels stay byte-identical to before
            out.pop("first_malicious_ts", None)
        return out


# ── mav:control ─────────────────────────────────────────────────────────────────
class SenderMatch(Contract):
    src_ip: IpStr
    src_port: Port
    sys_id: MavId


class Control(VersionedContract):
    """Written ONLY by the backend approval endpoint after an admin approves."""

    control_id: UUID
    action: ControlAction
    approval_id: UUID
    match: SenderMatch
    expires_at: Ts
    ts: Ts

    @model_validator(mode="after")
    def _expires_after_ts(self) -> Self:
        if self.expires_at <= self.ts:
            raise ValueError("expires_at must be later than ts")
        return self


# ── mav:settings (ADR-0008) ─────────────────────────────────────────────────────
Threshold = Annotated[float, Strict(), Field(ge=0, le=1, allow_inf_nan=False)]


class AttackThresholds(Contract):
    """Per attack type: alert when P(attack) reaches this threshold (None = the global one)."""

    command_injection: Threshold | None
    replay: Threshold | None
    flooding: Threshold | None
    spoofed_sysid: Threshold | None
    gps_tampering: Threshold | None
    param_tampering: Threshold | None
    mission_tampering: Threshold | None
    telemetry_tampering: Threshold | None


class RuleSwitches(Contract):
    """Fast-path rules on/off."""

    unknown_sysid_command: Bool
    sysid_two_endpoints: Bool
    telemetry_physics: Bool = True  # ADR-0015; optional so older snapshots stay valid
    replayed_command: Bool = True  # ADR-0017; optional so older snapshots stay valid


class DetectionSettings(VersionedContract):
    """Full detection-settings snapshot; written ONLY by the backend, read by ml inference."""

    settings_id: UUID
    ts: Ts
    xgb_threshold: Threshold | None
    iforest_threshold: Threshold | None
    attack_thresholds: AttackThresholds
    rules: RuleSwitches


# ── agent:steps ─────────────────────────────────────────────────────────────────
class AgentStep(VersionedContract):
    step_id: UUID
    run_id: UUID
    seq: Count
    ts: Ts
    mode: AgentMode
    node: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]
    kind: AgentStepKind
    summary: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    data: JsonObject


# ── Component catalogue (Drone Anatomy, ADR-0002) ───────────────────────────────
class Camera(Contract):
    position: Vec3
    target: Vec3


class Detection(Contract):
    features: list[str]
    rules: list[str]
    models: list[str]
    summary: Annotated[str, StringConstraints(min_length=1)] | None = None


class Mitigation(Contract):
    layer: MitigationLayer
    text: Annotated[str, StringConstraints(min_length=1)]
    active: Bool = False


class Threat(Contract):
    threat_id: Annotated[str, StringConstraints(pattern=r"^T-[A-Z]+-[0-9]{2}$")]
    name: Annotated[str, StringConstraints(min_length=1)]
    background: Annotated[str, StringConstraints(min_length=1)] | None = None
    severity: Severity
    likelihood: Likelihood
    impact_tags: Annotated[list[ImpactTag], Field(min_length=1), AfterValidator(_unique)]
    attack_type: AttackType | None
    simulated: Bool
    scenario: Annotated[str, StringConstraints(pattern=r"^scenarios/[a-z0-9_]+\.yaml$")] | None
    mavlink_messages: list[MavlinkRef]
    detection: Detection
    mitigations: Annotated[list[Mitigation], Field(min_length=1)]
    references: list[str]

    @model_validator(mode="after")
    def _simulation_rules(self) -> Self:
        if self.simulated:
            if self.scenario is None:
                raise ValueError("simulated threats need a scenario file")
            if self.attack_type in (None, AttackType.NORMAL):
                raise ValueError("simulated threats need a non-normal attack_type")
        elif self.scenario is not None or self.attack_type is not None:
            # Documented-only (RF/hardware/firmware) threats never carry a scenario or command.
            raise ValueError("documented-only threats must have scenario and attack_type null")
        return self


class Component(VersionedContract):
    id: ComponentId
    name: Annotated[str, StringConstraints(min_length=1)]
    mesh_node: Annotated[str, StringConstraints(min_length=1)]
    camera: Camera
    role: Annotated[str, StringConstraints(min_length=1)]
    hardware: list[Annotated[str, StringConstraints(min_length=1)]] = Field(default_factory=list)
    mavlink_out: list[MavlinkRef]
    mavlink_in: list[MavlinkRef]
    px4_params: list[Annotated[str, StringConstraints(pattern=r"^[A-Z0-9_]+$")]]
    threats: list[Threat]


# ── WebSocket /ws/live ──────────────────────────────────────────────────────────
class WsMessage(Contract):
    """A mav:messages entry together with its stream ID (ADR-0001)."""

    id: StreamId
    msg: MavMessage


class WsFrame(Contract):
    type: Literal["batch"]
    seq: Count
    messages: list[WsMessage]
    alerts: list[Alert]
    agent_steps: list[AgentStep]
    dropped: Count


# contracts/<name>.schema.json -> model (used by validation helpers and tests).
CONTRACT_MODELS: dict[str, type[Contract]] = {
    "mav_message": MavMessage,
    "alert": Alert,
    "label": Label,
    "control": Control,
    "detection_settings": DetectionSettings,
    "agent_step": AgentStep,
    "component": Component,
    "ws_frame": WsFrame,
}
