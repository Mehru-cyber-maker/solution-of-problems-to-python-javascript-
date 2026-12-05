"""The ``telemetry_physics`` fast-path rule switch (Phase 8d, ADR-0015).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-05

Seeds the ``detection.rules.telemetry_physics`` setting (on). The ML service reads it from the
``mav:settings`` snapshot like the other rule switches.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_SETTINGS: tuple[tuple[str, object, str], ...] = (
    (
        "detection.rules.telemetry_physics",
        True,
        "Fast-path rule: physically inconsistent telemetry (altitude, attitude, battery) alerts",
    ),
)


def upgrade() -> None:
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
