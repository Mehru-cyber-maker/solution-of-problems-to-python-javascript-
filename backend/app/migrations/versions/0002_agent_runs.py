"""Sentinel agent runs (Phase 5).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-04

``agent_runs``: one row per investigation or chat turn (status, decision, provider and model,
tokens, estimated cost, the report). The partial unique index allows exactly one *automatic*
investigation per alert, so the alert trigger stays idempotent under at-least-once delivery
(the ML service re-publishes a growing alert under the same ``alert_id``).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RUN_MODES = ("investigation", "chat")
RUN_TRIGGERS = ("auto", "manual", "chat")
RUN_STATUS = ("running", "completed", "degraded", "failed")
DECISIONS = ("block_sender", "monitor", "dismiss")


def _check(column: str, values: Sequence[str]) -> sa.CheckConstraint:
    allowed = ", ".join(f"'{v}'" for v in values)
    return sa.CheckConstraint(f"{column} IN ({allowed})", name=f"{column}_allowed")


def upgrade() -> None:
    uuid = pg.UUID(as_uuid=True)
    op.create_table(
        "agent_runs",
        sa.Column("run_id", uuid, primary_key=True),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("alert_id", uuid, sa.ForeignKey("alerts.alert_id")),
        sa.Column("conversation_id", uuid),
        sa.Column("requested_by", sa.String(128), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="running"),
        sa.Column("decision", sa.String(16)),
        sa.Column("prompt_version", sa.String(32), nullable=False),
        sa.Column("provider", sa.String(64)),
        sa.Column("model", sa.String(128)),
        sa.Column("llm_calls", sa.Integer, nullable=False, server_default="0"),
        sa.Column("tool_calls", sa.Integer, nullable=False, server_default="0"),
        sa.Column("input_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("cache_read_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("cache_write_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Numeric(12, 6)),
        sa.Column("degraded_reason", sa.Text),
        sa.Column("checker", pg.JSONB, nullable=False, server_default="{}"),
        sa.Column("report_id", uuid, sa.ForeignKey("reports.id")),
        sa.Column("question", sa.Text),
        sa.Column("answer", sa.Text),
        sa.Column(
            "started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        _check("mode", RUN_MODES),
        _check("trigger", RUN_TRIGGERS),
        _check("status", RUN_STATUS),
        sa.CheckConstraint(
            "decision IS NULL OR decision IN ('block_sender', 'monitor', 'dismiss')",
            name="decision_allowed",
        ),
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_agent_runs_auto_alert ON agent_runs (alert_id) "
        "WHERE trigger = 'auto'"
    )
    op.execute("CREATE INDEX ix_agent_runs_started ON agent_runs (started_at DESC, run_id)")
    op.create_index("ix_agent_runs_alert_id", "agent_runs", ["alert_id"])
    op.create_index("ix_agent_runs_conversation", "agent_runs", ["conversation_id", "started_at"])


def downgrade() -> None:
    op.drop_table("agent_runs")
