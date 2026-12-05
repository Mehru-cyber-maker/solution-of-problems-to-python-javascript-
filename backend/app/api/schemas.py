"""API request/response models (they are also the OpenAPI schema the web client is generated from).

Stream payloads reuse the shared contracts (``dronenet_common``): a message is a ``WsMessage``
(``{"id": <stream id>, "msg": MavMessage}``), exactly as on ``/ws/live``, and an alert carries every
``Alert`` contract field. Times are Unix epoch seconds (float, UTC) like every contract.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from dronenet_common import Alert as AlertContract
from dronenet_common import AttackType
from dronenet_common import Component as ComponentContract

T = TypeVar("T")

Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$"
    ),
]


def epoch(value: datetime | None) -> float | None:
    return None if value is None else value.timestamp()


class Page(BaseModel, Generic[T]):
    items: list[T]
    next_cursor: str | None = Field(
        description="pass as ?cursor= to get the next page; null on the last page"
    )


# ── auth / users ────────────────────────────────────────────────────────────────
class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    role: Literal["admin", "analyst"]
    is_active: bool
    created_at: float
    last_login_at: float | None


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: Email
    password: Annotated[str, StringConstraints(min_length=1, max_length=1024)]
    # The web UI asks for the refresh token as an httpOnly cookie instead of in the body (ADR-0014).
    refresh_in_cookie: bool = False


class RefreshIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Omitted by the web UI: the token then comes from the httpOnly cookie (ADR-0014).
    refresh_token: Annotated[str, StringConstraints(min_length=16, max_length=256)] | None = None


class TokenOut(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 - OAuth2 type
    expires_in: int
    # null when the refresh token was set as a cookie: page scripts never see it (ADR-0014).
    refresh_token: str | None
    refresh_expires_in: int
    user: UserOut


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: Email
    password: Annotated[str, StringConstraints(min_length=12, max_length=1024)]
    role: Literal["admin", "analyst"]


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["admin", "analyst"] | None = None
    is_active: bool | None = None
    password: Annotated[str, StringConstraints(min_length=12, max_length=1024)] | None = None
    reason: Annotated[str, StringConstraints(min_length=3, max_length=500)]


# ── drones / traffic ────────────────────────────────────────────────────────────
class DroneOut(BaseModel):
    drone_id: int
    name: str
    first_seen: float
    last_seen: float


class TrafficBucket(BaseModel):
    bucket: float = Field(description="start of the 1-minute bucket (epoch s)")
    drone_id: int
    msg_type: str
    direction: str
    n: int
    bytes: int
    unsigned_n: int


class TrafficStats(BaseModel):
    since: float
    until: float
    total_messages: int
    total_bytes: int
    by_type: dict[str, int]
    buckets: list[TrafficBucket]


# ── alerts ──────────────────────────────────────────────────────────────────────
class AlertOut(AlertContract):
    """The ``mav:alerts`` contract plus bookkeeping the backend adds."""

    received_at: float
    updated_at: float
    updates: int


class AlertStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["open", "investigating", "resolved", "dismissed"] = Field(
        description="awaiting_approval is set only by the approval workflow"
    )
    reason: Annotated[str, StringConstraints(min_length=3, max_length=500)]


# ── incidents ───────────────────────────────────────────────────────────────────
class IncidentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Annotated[str, StringConstraints(min_length=3, max_length=200)]
    summary: Annotated[str, StringConstraints(min_length=1, max_length=20_000)]
    attack_type: AttackType | None = None
    drone_id: Annotated[int, Field(ge=1, le=255)] | None = None
    alert_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)
    notes: Annotated[str, StringConstraints(max_length=20_000)] = ""


class IncidentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Annotated[str, StringConstraints(min_length=3, max_length=200)] | None = None
    summary: Annotated[str, StringConstraints(min_length=1, max_length=20_000)] | None = None
    notes: Annotated[str, StringConstraints(max_length=20_000)] | None = None
    alert_ids: list[uuid.UUID] | None = Field(default=None, max_length=100)


class IncidentOut(BaseModel):
    id: uuid.UUID
    title: str
    summary: str
    attack_type: AttackType | None
    drone_id: int | None
    alert_ids: list[uuid.UUID]
    notes: str
    created_by: uuid.UUID | None
    created_at: float
    updated_at: float


class IncidentMatch(BaseModel):
    incident: IncidentOut
    similarity: float = Field(description="cosine similarity, 1 = identical")


# ── approvals / controls ────────────────────────────────────────────────────────
class SenderTarget(BaseModel):
    src_ip: str
    src_port: int
    sys_id: int


class ApprovalOut(BaseModel):
    id: uuid.UUID
    alert_id: uuid.UUID | None
    action: Literal["block_sender", "unblock_sender"]
    target: SenderTarget
    evidence_msg_ids: list[str]
    status: Literal["pending", "approved", "rejected", "expired"]
    requested_by: str
    request_reason: str
    decided_by: uuid.UUID | None
    reason: str | None
    created_at: float
    expires_at: float
    decided_at: float | None


class ControlOut(BaseModel):
    control_id: uuid.UUID
    approval_id: uuid.UUID
    block_id: uuid.UUID | None = None
    action: Literal["block_sender", "unblock_sender"]
    match: SenderTarget
    ts: float
    expires_at: float
    stream_id: str | None = Field(description="null until the entry is on mav:control (outbox)")
    published_at: float | None = None


Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


class ApprovalRequestIn(BaseModel):
    """An analyst or admin asks for the alert's evidence sender to be blocked."""

    model_config = ConfigDict(extra="forbid")
    alert_id: uuid.UUID
    reason: Reason


class ApprovalRequestOut(BaseModel):
    outcome: Literal["pending_approval", "already_pending"]
    detail: str
    target: SenderTarget
    target_evidence: list[str]
    approval: ApprovalOut


class ApprovalDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Reason = Field(description="mandatory; recorded in the audit log")


class ApprovalRejectIn(ApprovalDecisionIn):
    alert_status: Literal["open", "dismissed"] = Field(
        "open", description="where the alert goes once no other request for it is pending"
    )


class BlockOut(BaseModel):
    id: uuid.UUID
    approval_id: uuid.UUID
    alert_id: uuid.UUID | None
    match: SenderTarget
    status: Literal["active", "unblocked", "expired"]
    created_at: float
    expires_at: float
    renewals: int
    ended_at: float | None
    ended_by: str | None
    end_reason: str | None


class ApprovalDecisionOut(BaseModel):
    approval: ApprovalOut
    block: BlockOut | None = None
    control: ControlOut | None = None
    published: bool = Field(
        False, description="the control is on mav:control (false: queued, retried every few s)"
    )


class BlockRenewIn(ApprovalDecisionIn):
    minutes: Annotated[int, Field(ge=1, le=10080)] | None = Field(
        None, description="new lifetime from now; default: the blocks.ttl_min setting"
    )


class BlockActionOut(BaseModel):
    block: BlockOut
    control: ControlOut
    published: bool


# ── audit / agent / reports / settings / pcaps ──────────────────────────────────
class AuditOut(BaseModel):
    id: int
    ts: float
    actor: str
    actor_id: uuid.UUID | None
    action: str
    target_type: str | None
    target_id: str | None
    reason: str | None
    ip: str | None
    request_id: str | None
    data: dict[str, Any]


class ReportOut(BaseModel):
    id: uuid.UUID
    alert_id: uuid.UUID | None
    run_id: uuid.UUID | None
    title: str
    format: str
    body: str
    data: dict[str, Any]
    created_by: str
    created_at: float


class ReportSummary(BaseModel):
    id: uuid.UUID
    alert_id: uuid.UUID | None
    run_id: uuid.UUID | None
    title: str
    created_by: str
    created_at: float


class SettingSchema(BaseModel):
    kind: Literal["threshold", "int", "bool"]
    nullable: bool
    minimum: float | None
    maximum: float | None
    default: Any
    consumer: Literal["ml", "approvals", "agent"]


class SettingOut(BaseModel):
    key: str
    value: Any
    description: str
    updated_at: float
    updated_by: str | None
    schema_: SettingSchema | None = Field(None, alias="schema", serialization_alias="schema")

    model_config = ConfigDict(populate_by_name=True)


class SettingsPatch(BaseModel):
    """Change several settings at once (all or none); the reason is audited per key."""

    model_config = ConfigDict(extra="forbid")
    values: Annotated[dict[str, Any], Field(min_length=1, max_length=50)]
    reason: Reason


class SettingChange(BaseModel):
    key: str
    old: Any
    new: Any


class SettingsPatchOut(BaseModel):
    changed: list[SettingChange]
    settings: list[SettingOut]
    published: bool = Field(
        description="a detection-settings snapshot was written to mav:settings for the ML service"
    )


class PcapOut(BaseModel):
    object_name: str
    size: int
    last_modified: float | None
    metadata: dict[str, str]


class PcapUrl(BaseModel):
    object_name: str
    url: str
    expires_in: int


# ── Sentinel agent (Phase 5) ────────────────────────────────────────────────────
class AgentRunOut(BaseModel):
    run_id: uuid.UUID
    mode: Literal["investigation", "chat"]
    trigger: Literal["auto", "manual", "chat"]
    alert_id: uuid.UUID | None
    conversation_id: uuid.UUID | None
    requested_by: str
    status: Literal["running", "completed", "degraded", "failed"]
    decision: Literal["block_sender", "monitor", "dismiss"] | None
    prompt_version: str
    provider: str | None
    model: str | None
    llm_calls: int
    tool_calls: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    cost_usd: float | None = Field(description="estimated from list prices; null = price unknown")
    degraded_reason: str | None
    checker: dict[str, Any]
    report_id: uuid.UUID | None
    started_at: float
    finished_at: float | None


class InvestigateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alert_id: uuid.UUID


class ChatIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=2000)
    conversation_id: uuid.UUID | None = Field(
        None, description="continue a conversation (the run_id of its first question)"
    )
    alert_id: uuid.UUID | None = Field(None, description="the alert the analyst is looking at")


class ChatOut(BaseModel):
    run_id: uuid.UUID
    conversation_id: uuid.UUID
    answer: str
    status: Literal["completed", "degraded", "failed"]
    degraded_reason: str | None
    checker: dict[str, Any] | None
    usage: dict[str, Any]
    duration_s: float


# ── components (Drone Anatomy, ADR-0015) ────────────────────────────────────────
RiskLevel = Literal["none", "low", "medium", "high"]


class ComponentRisk(BaseModel):
    """Live risk: max over the component's active alerts of score x severity weight."""

    score: float = Field(ge=0, le=1)
    level: RiskLevel
    active_alerts: int = Field(description="open, investigating or awaiting_approval")
    top_alert_id: uuid.UUID | None
    top_attack_type: AttackType | None


class ComponentOut(BaseModel):
    component: ComponentContract
    risk: ComponentRisk


class DetectionMetrics(BaseModel):
    """Numbers for one attack type from the deployed model bundle's evaluation.json."""

    attack_type: AttackType
    precision: float | None
    recall: float | None
    f1: float | None
    roc_auc: float | None
    support: int | None
    baseline_f1: float | None = Field(description="rule-based baseline on the same test windows")
    detection_rate: float | None = Field(description="share of held-out runs detected")
    latency_p50_ms: float | None
    latency_p95_ms: float | None


class ComponentMetrics(BaseModel):
    model_version: str | None = Field(description="null when no evaluation is available")
    synthetic: bool | None
    false_alarms_per_hour: float | None
    per_type: list[DetectionMetrics]


class ComponentDetail(ComponentOut):
    metrics: ComponentMetrics
    recent_alerts: list[AlertOut]


class ShapFeature(BaseModel):
    feature: str
    attack_type: AttackType
    value: float = Field(description="mean |SHAP| of the feature for that predicted class")
    components: list[str]


class ComponentShap(BaseModel):
    component_id: str
    model_version: str | None
    share: dict[str, float] = Field(
        description="attack type -> this component's share of the class's global |SHAP| (0..1)"
    )
    features: list[ShapFeature] = Field(description="global features tagged with this component")
    by_component: dict[str, dict[str, float]] = Field(
        description="attack type -> component -> global |SHAP| split equally across feature tags"
    )


# ── demo runs (Drone Anatomy "Run demo", admin + DEMO_MODE only) ────────────────
class DemoRunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Annotated[str, StringConstraints(min_length=3, max_length=500)] = "Drone Anatomy demo"


class DemoRunOut(BaseModel):
    run_id: uuid.UUID
    scenario_id: str
    scenario: str
    status: Literal["running", "completed", "failed", "timeout"]
    started_at: float
    finished_at: float | None
    exit_code: int | None
    requested_by: str


class DemoScenarioOut(BaseModel):
    scenario_id: str
    scenario: str
    attack_type: AttackType
    threat_ids: list[str]
    component_ids: list[str]
