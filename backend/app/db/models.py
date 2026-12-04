"""SQLAlchemy 2 models. The schema itself is created by Alembic (``app/migrations``); these models
mirror it for queries. TimescaleDB objects (hypertable, retention policy, ``messages_1m`` continuous
aggregate) and the append-only trigger on ``audit_log`` exist only in the migration.

Enumerations are ``text`` columns with CHECK constraints (values from ``dronenet_common`` enums),
which keeps migrations simple when an enum grows (ADR-0002 added attack types once already).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Integer,
    MetaData,
    Numeric,
    SmallInteger,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, INET, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMBEDDING_DIM = 384

NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)
    type_annotation_map = {  # noqa: RUF012 - SQLAlchemy reads it as a class attribute
        dict[str, Any]: JSONB,
        datetime: DateTime(timezone=True),
    }


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(254), unique=True)  # stored lower-case
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(16))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_login_at: Mapped[datetime | None]


class Session(Base):
    """A login session: one refresh-token family. Revoking it ends every token in the family."""

    __tablename__ = "sessions"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_used_at: Mapped[datetime] = mapped_column(server_default=func.now())
    revoked_at: Mapped[datetime | None]
    revoked_reason: Mapped[str | None] = mapped_column(String(64))
    ip: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(String(256))


class RefreshToken(Base):
    """Only the SHA-256 of a refresh token is stored. ``used_at`` set = rotated; presenting a used
    token again is reuse, which revokes the whole session (NFR-14)."""

    __tablename__ = "refresh_tokens"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    issued_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]


class Drone(Base):
    __tablename__ = "drones"
    drone_id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(String(64))
    first_seen: Mapped[datetime]
    last_seen: Mapped[datetime]


class Message(Base):
    """``mav:messages`` entries. ``msg_id`` is the Redis stream entry ID (the contract's message
    ID); ``mav_msg_id`` is the MAVLink message number. TimescaleDB hypertable on ``ts``."""

    __tablename__ = "messages"
    ts: Mapped[datetime] = mapped_column(primary_key=True)
    msg_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    drone_id: Mapped[int] = mapped_column(SmallInteger)
    src_ip: Mapped[str] = mapped_column(INET)
    src_port: Mapped[int] = mapped_column(Integer)
    dst_port: Mapped[int] = mapped_column(Integer)
    sys_id: Mapped[int] = mapped_column(SmallInteger)
    comp_id: Mapped[int] = mapped_column(SmallInteger)
    seq: Mapped[int] = mapped_column(SmallInteger)
    mav_msg_id: Mapped[int] = mapped_column(Integer)
    msg_type: Mapped[str] = mapped_column(String(64))
    length: Mapped[int] = mapped_column(SmallInteger)
    signed: Mapped[bool] = mapped_column(Boolean)
    direction: Mapped[str] = mapped_column(String(16))
    payload: Mapped[dict[str, Any]]
    raw_hex: Mapped[str | None] = mapped_column(Text)


class Alert(Base):
    __tablename__ = "alerts"
    alert_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    ts: Mapped[datetime]
    drone_id: Mapped[int] = mapped_column(SmallInteger)
    attack_type: Mapped[str] = mapped_column(String(32))
    score: Mapped[float] = mapped_column(Float)
    evidence_msg_ids: Mapped[list[str]] = mapped_column(ARRAY(String(32)))
    shap_top_features: Mapped[list[Any]] = mapped_column(JSONB)
    model_version: Mapped[str] = mapped_column(String(128))
    affected_components: Mapped[list[str]] = mapped_column(ARRAY(String(64)))
    status: Mapped[str] = mapped_column(String(24))
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updates: Mapped[int] = mapped_column(Integer, default=1)


class Incident(Base):
    __tablename__ = "incidents"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text)
    attack_type: Mapped[str | None] = mapped_column(String(32))
    drone_id: Mapped[int | None] = mapped_column(SmallInteger)
    alert_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))
    embedding_model: Mapped[str] = mapped_column(String(64))


class Approval(Base):
    """A request for a state-changing action (FR-31): ``pending`` -> ``approved`` | ``rejected`` |
    ``expired``. Created by the agent's ``block_sender`` tool or an analyst; decided by an admin
    (``app.approvals``), which is the only path that writes ``mav:control``.
    """

    __tablename__ = "approvals"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    alert_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("alerts.alert_id"))
    action: Mapped[str] = mapped_column(String(32))
    target: Mapped[dict[str, Any]]  # {"src_ip", "src_port", "sys_id"} — from evidence only
    evidence_msg_ids: Mapped[list[str]] = mapped_column(ARRAY(String(32)))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    requested_by: Mapped[str] = mapped_column(String(128))  # "user:<uuid>" or "agent:<run_id>"
    request_reason: Mapped[str] = mapped_column(Text)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    reason: Mapped[str | None] = mapped_column(Text)  # the decision reason (required in Phase 6)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]
    decided_at: Mapped[datetime | None]


class Block(Base):
    """An approved block (migration 0003): ``active`` -> ``unblocked`` | ``expired``."""

    __tablename__ = "blocks"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    approval_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("approvals.id"), unique=True)
    alert_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("alerts.alert_id"))
    match: Mapped[dict[str, Any]]  # {"src_ip", "src_port", "sys_id"}
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    renewals: Mapped[int] = mapped_column(Integer, default=0)
    ended_at: Mapped[datetime | None]
    ended_by: Mapped[str | None] = mapped_column(String(254))
    end_reason: Mapped[str | None] = mapped_column(Text)


class ControlEntry(Base):
    """``mav:control`` entries (transactional outbox, migration 0003): written in the decision's
    transaction; ``stream_id`` is set once the entry is on the stream. Published in ``seq`` order.
    """

    __tablename__ = "controls"
    control_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    approval_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("approvals.id"))
    block_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("blocks.id"))
    action: Mapped[str] = mapped_column(String(32))
    match: Mapped[dict[str, Any]]
    ts: Mapped[datetime]
    expires_at: Mapped[datetime]
    stream_id: Mapped[str | None] = mapped_column(String(32))
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), unique=True)
    published_at: Mapped[datetime | None]


class AuditLog(Base):
    """Append-only: a database trigger rejects UPDATE, DELETE and TRUNCATE (FR-34)."""

    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(server_default=func.now())
    actor: Mapped[str] = mapped_column(
        String(254)
    )  # email, "agent:<run_id>", "system", "anonymous"
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    action: Mapped[str] = mapped_column(String(64))
    target_type: Mapped[str | None] = mapped_column(String(32))
    target_id: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(String(45))
    request_id: Mapped[str | None] = mapped_column(String(64))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class AgentStepRow(Base):
    __tablename__ = "agent_steps"
    step_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    seq: Mapped[int] = mapped_column(Integer)
    ts: Mapped[datetime]
    mode: Mapped[str] = mapped_column(String(16))
    node: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(24))
    summary: Mapped[str] = mapped_column(String(500))
    data: Mapped[dict[str, Any]]
    stream_id: Mapped[str | None] = mapped_column(String(32))


class Report(Base):
    __tablename__ = "reports"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    alert_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("alerts.alert_id"))
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    title: Mapped[str] = mapped_column(String(200))
    format: Mapped[str] = mapped_column(String(16), default="markdown")
    body: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Setting(Base):
    """Admin settings (FR-26, FR-35). Phase 4 seeds and reads them; Phase 6 adds editing."""

    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    description: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_by: Mapped[str | None] = mapped_column(String(254))


class AgentRun(Base):
    """One Sentinel investigation or chat turn (migration 0002)."""

    __tablename__ = "agent_runs"
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    mode: Mapped[str] = mapped_column(String(16))
    trigger: Mapped[str] = mapped_column(String(16))
    alert_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("alerts.alert_id"))
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    requested_by: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), default="running")
    decision: Mapped[str | None] = mapped_column(String(16))
    prompt_version: Mapped[str] = mapped_column(String(32))
    provider: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(128))
    llm_calls: Mapped[int] = mapped_column(Integer, default=0)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float | None] = mapped_column(Numeric(12, 6, asdecimal=False))
    degraded_reason: Mapped[str | None] = mapped_column(Text)
    checker: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    report_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("reports.id"))
    question: Mapped[str | None] = mapped_column(Text)
    answer: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]
