"""Append-only audit log (FR-34). Rows are only ever INSERTed; the database rejects UPDATE, DELETE
and TRUNCATE on ``audit_log`` with a trigger, so even a bug cannot rewrite history."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AuditLog
from app.requestctx import request_id

log = logging.getLogger("backend.audit")


async def record(
    db: AsyncSession,
    *,
    actor: str,
    action: str,
    actor_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: str | uuid.UUID | None = None,
    reason: str | None = None,
    ip: str | None = None,
    data: dict[str, Any] | None = None,
) -> None:
    """Add an audit row to the caller's transaction (it commits with the change it describes)."""
    row = AuditLog(
        actor=actor[:254],
        actor_id=actor_id,
        action=action,
        target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
        reason=reason,
        ip=ip,
        request_id=request_id.get(),
        data=data or {},
    )
    db.add(row)
    log.info(
        "audit",
        extra={
            "action": action,
            "actor": actor,
            "target_type": target_type,
            "target_id": row.target_id,
        },
    )
