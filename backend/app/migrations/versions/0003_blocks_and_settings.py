"""Approval decisions, blocks and the control outbox (Phase 6, ADR-0008).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-04

- ``blocks``: one row per approved ``block_sender`` (active -> unblocked | expired). A partial
  unique index allows one *active* block per sender (src_ip, src_port, sys_id).
- ``controls``: ``block_id`` (which block an entry belongs to), ``seq`` (publish order) and
  ``published_at``. A control row is written in the transaction of the decision that causes it;
  ``stream_id IS NULL`` means "not yet on ``mav:control``" (transactional outbox), and publishers
  send every unpublished row in ``seq`` order, so an unblock can never overtake its block.
- ``settings``: per-attack-type thresholds, fast-path rule switches and the four-eyes rule.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BLOCK_STATUS = ("active", "unblocked", "expired")
ATTACK_TYPES = (
    "command_injection",
    "replay",
    "flooding",
    "spoofed_sysid",
    "gps_tampering",
    "param_tampering",
    "mission_tampering",
    "telemetry_tampering",
)
NEW_SETTINGS: tuple[tuple[str, object, str], ...] = (
    *(
        (
            f"detection.threshold.{t}",
            None,
            f"Classifier threshold when the predicted type is {t}; null = detection.xgb_threshold",
        )
        for t in ATTACK_TYPES
    ),
    (
        "detection.rules.unknown_sysid_command",
        True,
        "Fast-path rule: an unknown sys_id sending a command alerts at once",
    ),
    (
        "detection.rules.sysid_two_endpoints",
        True,
        "Fast-path rule: one sys_id seen from two endpoints, interleaved, alerts at once",
    ),
    (
        "approvals.four_eyes",
        True,
        "Four-eyes rule: the person who requested a block cannot approve it",
    ),
)


def _check(column: str, values: Sequence[str]) -> sa.CheckConstraint:
    allowed = ", ".join(f"'{v}'" for v in values)
    return sa.CheckConstraint(f"{column} IN ({allowed})", name=f"{column}_allowed")


def _ts(name: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    uuid = pg.UUID(as_uuid=True)
    op.create_table(
        "blocks",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("approval_id", uuid, sa.ForeignKey("approvals.id"), nullable=False, unique=True),
        sa.Column("alert_id", uuid, sa.ForeignKey("alerts.alert_id")),
        sa.Column("match", pg.JSONB, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        _ts("created_at"),
        _ts("expires_at"),
        sa.Column("renewals", sa.Integer, nullable=False, server_default="0"),
        _ts("ended_at", nullable=True),
        sa.Column("ended_by", sa.String(254)),
        sa.Column("end_reason", sa.Text),
        _check("status", BLOCK_STATUS),
        sa.CheckConstraint("expires_at > created_at", name="expires_after_created"),
        sa.CheckConstraint("(status = 'active') = (ended_at IS NULL)", name="ended_iff_not_active"),
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_blocks_active_sender ON blocks "
        "((match->>'src_ip'), ((match->>'src_port')::int), ((match->>'sys_id')::int)) "
        "WHERE status = 'active'"
    )
    op.execute("CREATE INDEX ix_blocks_status_expires ON blocks (status, expires_at)")
    op.execute("CREATE INDEX ix_blocks_created ON blocks (created_at DESC, id)")

    op.add_column("controls", sa.Column("block_id", uuid, sa.ForeignKey("blocks.id")))
    op.execute("ALTER TABLE controls ADD COLUMN seq bigint GENERATED ALWAYS AS IDENTITY")
    op.add_column("controls", _ts("published_at", nullable=True))
    op.execute("CREATE UNIQUE INDEX uq_controls_seq ON controls (seq)")
    op.execute("CREATE INDEX ix_controls_unpublished ON controls (seq) WHERE stream_id IS NULL")
    op.create_index("ix_controls_block_id", "controls", ["block_id"])

    settings = sa.table(
        "settings",
        sa.column("key", sa.String),
        sa.column("value", pg.JSONB),
        sa.column("description", sa.Text),
        sa.column("updated_by", sa.String),
    )
    op.execute(
        pg.insert(settings)
        .values(
            [
                {"key": k, "value": v, "description": d, "updated_by": "system"}
                for k, v, d in NEW_SETTINGS
            ]
        )
        .on_conflict_do_nothing(index_elements=["key"])
    )


def downgrade() -> None:
    op.execute(
        sa.text("DELETE FROM settings WHERE key = ANY(:keys)").bindparams(
            keys=[k for k, _, _ in NEW_SETTINGS]
        )
    )
    op.drop_index("ix_controls_block_id", table_name="controls")
    op.execute("DROP INDEX ix_controls_unpublished")
    op.execute("DROP INDEX uq_controls_seq")
    op.drop_column("controls", "published_at")
    op.drop_column("controls", "seq")
    op.drop_column("controls", "block_id")
    op.drop_table("blocks")
