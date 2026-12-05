"""Initial schema (Phase 4).

Revision ID: 0001
Revises:
Create Date: 2026-12-04

Tables: users, sessions, refresh_tokens, drones, messages, alerts, incidents, approvals, controls,
audit_log, agent_steps, reports, settings. pgvector is required (incident search, HNSW index).

TimescaleDB (``timescale`` option, from ``DB_TIMESCALE``):
- ``required`` (default): ``messages`` becomes a hypertable (1 h chunks) with a retention policy
  (``MESSAGES_RETENTION_DAYS``, default 7) and ``messages_1m`` is a continuous aggregate refreshed
  every minute (real-time aggregation on). Fails if the extension is not installed.
- ``optional``: the same when TimescaleDB is available; otherwise a plain table and a plain
  ``messages_1m`` view with the same columns. Only for tests on a plain PostgreSQL.

Enum values are frozen here on purpose (a migration must not change when the code does).
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql as pg

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLES = ("admin", "analyst")
ATTACK_TYPES = (
    "normal",
    "command_injection",
    "replay",
    "flooding",
    "spoofed_sysid",
    "gps_tampering",
    "param_tampering",
    "mission_tampering",
    "telemetry_tampering",
)
ALERT_STATUS = ("open", "investigating", "awaiting_approval", "resolved", "dismissed")
APPROVAL_STATUS = ("pending", "approved", "rejected", "expired")
CONTROL_ACTIONS = ("block_sender", "unblock_sender")
DIRECTIONS = ("drone_to_gcs", "gcs_to_drone", "unknown")
AGENT_MODES = ("investigation", "chat")
STEP_KINDS = (
    "thought",
    "tool_call",
    "tool_result",
    "analysis",
    "decision",
    "approval_request",
    "guardrail",
    "report",
    "answer",
    "error",
    "final",
)
EMBEDDING_DIM = 384

DEFAULT_SETTINGS = (
    ("detection.xgb_threshold", None, "XGBoost attack-probability threshold; null = model bundle"),
    ("detection.iforest_threshold", None, "Isolation Forest threshold; null = model bundle"),
    ("approvals.ttl_min", 15, "Minutes before a pending approval expires"),
    ("blocks.ttl_min", 60, "Minutes before an approved block expires unless renewed"),
    ("agent.max_steps", 12, "Maximum agent steps per run"),
    ("agent.token_budget", 60000, "Maximum LLM tokens per agent run"),
)


def _check(column: str, values: Sequence[str]) -> sa.CheckConstraint:
    allowed = ", ".join(f"'{v}'" for v in values)
    return sa.CheckConstraint(f"{column} IN ({allowed})", name=f"{column}_allowed")


def _ts(name: str, *, nullable: bool = False, default_now: bool = False) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        nullable=nullable,
        server_default=sa.func.now() if default_now else None,
    )


def _option(key: str, env: str, default: str) -> str:
    value = op.get_context().config.attributes.get(key) if op.get_context().config else None
    return str(value if value is not None else os.environ.get(env, default))


def _timescale_available() -> bool:
    bind = op.get_bind()
    found = bind.execute(
        sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'timescaledb'")
    ).first()
    return found is not None


def upgrade() -> None:
    mode = _option("timescale", "DB_TIMESCALE", "required").lower()
    retention_days = int(_option("retention_days", "MESSAGES_RETENTION_DAYS", "7"))
    use_timescale = mode == "required" or _timescale_available()

    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    if use_timescale:
        op.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")

    uuid = pg.UUID(as_uuid=True)

    op.create_table(
        "users",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("email", sa.String(254), nullable=False, unique=True),
        sa.Column("password_hash", sa.Text, nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        _ts("created_at", default_now=True),
        _ts("last_login_at", nullable=True),
        _check("role", ROLES),
        sa.CheckConstraint("email = lower(email)", name="email_lower"),
    )
    op.create_table(
        "sessions",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("user_id", uuid, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        _ts("created_at", default_now=True),
        _ts("last_used_at", default_now=True),
        _ts("revoked_at", nullable=True),
        sa.Column("revoked_reason", sa.String(64)),
        sa.Column("ip", sa.String(45)),
        sa.Column("user_agent", sa.String(256)),
    )
    op.create_index("ix_sessions_user_id", "sessions", ["user_id"])
    op.create_table(
        "refresh_tokens",
        sa.Column("id", uuid, primary_key=True),
        sa.Column(
            "session_id", uuid, sa.ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        _ts("issued_at", default_now=True),
        _ts("expires_at"),
        _ts("used_at", nullable=True),
    )
    op.create_index("ix_refresh_tokens_session_id", "refresh_tokens", ["session_id"])

    op.create_table(
        "drones",
        sa.Column("drone_id", sa.SmallInteger, primary_key=True, autoincrement=False),
        sa.Column("name", sa.String(64), nullable=False),
        _ts("first_seen"),
        _ts("last_seen"),
    )

    op.create_table(
        "messages",
        _ts("ts"),
        sa.Column("msg_id", sa.String(32), nullable=False),
        sa.Column("drone_id", sa.SmallInteger, nullable=False),
        sa.Column("src_ip", pg.INET, nullable=False),
        sa.Column("src_port", sa.Integer, nullable=False),
        sa.Column("dst_port", sa.Integer, nullable=False),
        sa.Column("sys_id", sa.SmallInteger, nullable=False),
        sa.Column("comp_id", sa.SmallInteger, nullable=False),
        sa.Column("seq", sa.SmallInteger, nullable=False),
        sa.Column("mav_msg_id", sa.Integer, nullable=False),
        sa.Column("msg_type", sa.String(64), nullable=False),
        sa.Column("length", sa.SmallInteger, nullable=False),
        sa.Column("signed", sa.Boolean, nullable=False),
        sa.Column("direction", sa.String(16), nullable=False),
        sa.Column("payload", pg.JSONB, nullable=False),
        sa.Column("raw_hex", sa.Text),
        sa.PrimaryKeyConstraint("ts", "msg_id", name="pk_messages"),
        _check("direction", DIRECTIONS),
    )
    op.execute("CREATE INDEX ix_messages_drone_ts ON messages (drone_id, ts DESC)")
    op.execute("CREATE INDEX ix_messages_type_ts ON messages (msg_type, ts DESC)")
    op.execute("CREATE INDEX ix_messages_sender_ts ON messages (src_ip, src_port, ts DESC)")
    op.create_index("ix_messages_msg_id", "messages", ["msg_id"])
    if use_timescale:
        op.execute("SELECT create_hypertable('messages', by_range('ts', INTERVAL '1 hour'))")
        op.execute(f"SELECT add_retention_policy('messages', INTERVAL '{retention_days} days')")

    op.create_table(
        "alerts",
        sa.Column("alert_id", uuid, primary_key=True),
        _ts("ts"),
        sa.Column("drone_id", sa.SmallInteger, nullable=False),
        sa.Column("attack_type", sa.String(32), nullable=False),
        sa.Column("score", sa.Float, nullable=False),
        sa.Column("evidence_msg_ids", pg.ARRAY(sa.String(32)), nullable=False),
        sa.Column("shap_top_features", pg.JSONB, nullable=False),
        sa.Column("model_version", sa.String(128), nullable=False),
        sa.Column("affected_components", pg.ARRAY(sa.String(64)), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        _ts("received_at", default_now=True),
        _ts("updated_at", default_now=True),
        sa.Column("updates", sa.Integer, nullable=False, server_default="1"),
        _check("attack_type", ATTACK_TYPES),
        _check("status", ALERT_STATUS),
        sa.CheckConstraint("score >= 0 AND score <= 1", name="score_range"),
    )
    op.execute("CREATE INDEX ix_alerts_ts ON alerts (ts DESC, alert_id)")
    op.execute("CREATE INDEX ix_alerts_status_ts ON alerts (status, ts DESC)")
    op.execute("CREATE INDEX ix_alerts_drone_ts ON alerts (drone_id, ts DESC)")

    op.create_table(
        "incidents",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("summary", sa.Text, nullable=False),
        sa.Column("attack_type", sa.String(32)),
        sa.Column("drone_id", sa.SmallInteger),
        sa.Column("alert_ids", pg.ARRAY(uuid), nullable=False, server_default="{}"),
        sa.Column("notes", sa.Text, nullable=False, server_default=""),
        sa.Column("created_by", uuid, sa.ForeignKey("users.id")),
        _ts("created_at", default_now=True),
        _ts("updated_at", default_now=True),
        sa.Column("embedding", Vector(EMBEDDING_DIM), nullable=False),
        sa.Column("embedding_model", sa.String(64), nullable=False),
        sa.CheckConstraint(
            "attack_type IS NULL OR attack_type IN ("
            + ", ".join(f"'{v}'" for v in ATTACK_TYPES)
            + ")",
            name="attack_type_allowed",
        ),
    )
    op.execute("CREATE INDEX ix_incidents_created ON incidents (created_at DESC, id)")
    op.execute(
        "CREATE INDEX ix_incidents_embedding ON incidents USING hnsw (embedding vector_cosine_ops)"
    )

    op.create_table(
        "approvals",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("alert_id", uuid, sa.ForeignKey("alerts.alert_id")),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("target", pg.JSONB, nullable=False),
        sa.Column("evidence_msg_ids", pg.ARRAY(sa.String(32)), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("requested_by", sa.String(128), nullable=False),
        sa.Column("request_reason", sa.Text, nullable=False),
        sa.Column("decided_by", uuid, sa.ForeignKey("users.id")),
        sa.Column("reason", sa.Text),
        _ts("created_at", default_now=True),
        _ts("expires_at"),
        _ts("decided_at", nullable=True),
        _check("action", CONTROL_ACTIONS),
        _check("status", APPROVAL_STATUS),
        sa.CheckConstraint("expires_at > created_at", name="expires_after_created"),
        sa.CheckConstraint(
            "status = 'pending' OR (decided_at IS NOT NULL OR status = 'expired')",
            name="decided_has_time",
        ),
    )
    op.execute("CREATE INDEX ix_approvals_status ON approvals (status, created_at DESC)")
    # At-least-once delivery may run a tool twice: one pending request per alert/action/target.
    op.execute(
        "CREATE UNIQUE INDEX uq_approvals_pending ON approvals (alert_id, action, target) "
        "NULLS NOT DISTINCT WHERE status = 'pending'"
    )

    op.create_table(
        "controls",
        sa.Column("control_id", uuid, primary_key=True),
        sa.Column("approval_id", uuid, sa.ForeignKey("approvals.id"), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("match", pg.JSONB, nullable=False),
        _ts("ts"),
        _ts("expires_at"),
        sa.Column("stream_id", sa.String(32)),
        _check("action", CONTROL_ACTIONS),
    )
    op.create_index("ix_controls_approval_id", "controls", ["approval_id"])

    op.create_table(
        "audit_log",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), primary_key=True),
        _ts("ts", default_now=True),
        sa.Column("actor", sa.String(254), nullable=False),
        sa.Column("actor_id", uuid),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("target_type", sa.String(32)),
        sa.Column("target_id", sa.String(64)),
        sa.Column("reason", sa.Text),
        sa.Column("ip", sa.String(45)),
        sa.Column("request_id", sa.String(64)),
        sa.Column("data", pg.JSONB, nullable=False, server_default="{}"),
    )
    op.execute("CREATE INDEX ix_audit_log_ts ON audit_log (ts DESC, id)")
    op.create_index("ix_audit_log_action", "audit_log", ["action"])
    op.create_index("ix_audit_log_actor_id", "audit_log", ["actor_id"])
    op.execute("""
        CREATE FUNCTION audit_log_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_log is append-only: % refused', TG_OP
                USING ERRCODE = 'insufficient_privilege';
        END
        $$
        """)
    op.execute(
        "CREATE TRIGGER audit_log_no_update_delete BEFORE UPDATE OR DELETE ON audit_log "
        "FOR EACH ROW EXECUTE FUNCTION audit_log_append_only()"
    )
    op.execute(
        "CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log "
        "FOR EACH STATEMENT EXECUTE FUNCTION audit_log_append_only()"
    )

    op.create_table(
        "agent_steps",
        sa.Column("step_id", uuid, primary_key=True),
        sa.Column("run_id", uuid, nullable=False),
        sa.Column("seq", sa.Integer, nullable=False),
        _ts("ts"),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("node", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("summary", sa.String(500), nullable=False),
        sa.Column("data", pg.JSONB, nullable=False),
        sa.Column("stream_id", sa.String(32)),
        _check("mode", AGENT_MODES),
        _check("kind", STEP_KINDS),
    )
    op.create_index("ix_agent_steps_run_seq", "agent_steps", ["run_id", "seq"])

    op.create_table(
        "reports",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("alert_id", uuid, sa.ForeignKey("alerts.alert_id")),
        sa.Column("run_id", uuid),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("format", sa.String(16), nullable=False, server_default="markdown"),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("data", pg.JSONB, nullable=False, server_default="{}"),
        sa.Column("created_by", sa.String(128), nullable=False),
        _ts("created_at", default_now=True),
    )
    op.execute("CREATE INDEX ix_reports_created ON reports (created_at DESC, id)")
    op.create_index("ix_reports_alert_id", "reports", ["alert_id"])

    settings = op.create_table(
        "settings",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("value", pg.JSONB),
        sa.Column("description", sa.Text, nullable=False, server_default=""),
        _ts("updated_at", default_now=True),
        sa.Column("updated_by", sa.String(254)),
    )
    op.bulk_insert(
        settings,
        [
            {"key": k, "value": v, "description": d, "updated_by": "system"}
            for k, v, d in DEFAULT_SETTINGS
        ],
    )

    # 1-minute traffic aggregate (FR-29 traffic statistics; the agent's get_traffic_stats).
    select = (
        "SELECT {bucket} AS bucket, drone_id, msg_type, direction, count(*) AS n, "
        "sum(length)::bigint AS bytes, count(*) FILTER (WHERE NOT signed) AS unsigned_n "
        "FROM messages GROUP BY 1, drone_id, msg_type, direction"
    )
    if use_timescale:
        # Continuous aggregates cannot be created inside a transaction.
        with op.get_context().autocommit_block():
            op.execute(
                "CREATE MATERIALIZED VIEW messages_1m WITH (timescaledb.continuous, "
                "timescaledb.materialized_only = false) AS "
                + select.format(bucket="time_bucket(INTERVAL '1 minute', ts)")
                + " WITH NO DATA"
            )
            op.execute(
                "SELECT add_continuous_aggregate_policy('messages_1m', "
                "start_offset => INTERVAL '1 day', end_offset => INTERVAL '1 minute', "
                "schedule_interval => INTERVAL '1 minute')"
            )
    else:
        op.execute("CREATE VIEW messages_1m AS " + select.format(bucket="date_trunc('minute', ts)"))


def _relkind(bind: sa.Connection, name: str) -> str | None:
    """pg_class.relkind of a relation as str ('r', 'v', 'm', ...), or None if it does not exist.

    The cast matters: relkind is PostgreSQL's one-byte "char" type, which asyncpg returns as bytes
    (b'v'), so comparing the raw value with "v" is always false.
    """
    kind = bind.execute(
        sa.text("SELECT relkind::text FROM pg_class WHERE relname = :name"), {"name": name}
    ).scalar()
    return None if kind is None else str(kind)


def downgrade() -> None:
    bind = op.get_bind()
    is_cagg = _relkind(bind, "messages_1m") == "v" and (
        bind.execute(sa.text("SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'")).first()
        is not None
        and bind.execute(
            sa.text(
                "SELECT 1 FROM timescaledb_information.continuous_aggregates "
                "WHERE view_name = 'messages_1m'"
            )
        ).first()
        is not None
    )
    if is_cagg:
        with op.get_context().autocommit_block():
            op.execute("DROP MATERIALIZED VIEW IF EXISTS messages_1m")
    else:
        op.execute("DROP VIEW IF EXISTS messages_1m")

    for table in (
        "settings",
        "reports",
        "agent_steps",
        "audit_log",
        "controls",
        "approvals",
        "incidents",
        "alerts",
        "messages",
        "drones",
        "refresh_tokens",
        "sessions",
        "users",
    ):
        op.drop_table(table)
    op.execute("DROP FUNCTION IF EXISTS audit_log_append_only()")
    # Extensions are left installed: other databases on the server may use them.
