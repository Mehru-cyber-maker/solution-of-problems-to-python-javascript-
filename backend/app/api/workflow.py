"""Read access to agent steps, reports and the audit log.

Approvals, blocks and controls live in ``app.api.blocking``; settings in ``app.api.settings``.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import HTTPException, Query, status
from sqlalchemy import select

from app.api.pagination import Cursor, Limit, next_cursor, paginate
from app.api.schemas import (
    AuditOut,
    Page,
    ReportOut,
    ReportSummary,
)
from app.api.traffic import Epoch
from app.convert import agent_step_contract, dt, report_out
from app.db.models import AgentStepRow, AuditLog, Report
from app.deps import Db, admin_router, analyst_router
from dronenet_common import AgentStep

agent = analyst_router(prefix="/api/agent", tags=["agent"])
reports = analyst_router(prefix="/api/reports", tags=["reports"])
audit_log = admin_router(prefix="/api/audit", tags=["audit"])

MAX_RUN_STEPS = 2000


@agent.get(
    "/runs/{run_id}/steps", response_model=list[AgentStep], summary="Every step of one agent run"
)
async def run_steps(run_id: uuid.UUID, db: Db) -> list[AgentStep]:
    rows = (
        await db.execute(
            select(AgentStepRow)
            .where(AgentStepRow.run_id == run_id)
            .order_by(AgentStepRow.seq, AgentStepRow.ts)
            .limit(MAX_RUN_STEPS)
        )
    ).scalars()
    return [agent_step_contract(r) for r in rows]


@reports.get("", response_model=Page[ReportSummary], summary="Reports, newest first")
async def list_reports(
    db: Db, alert_id: uuid.UUID | None = None, limit: Limit = 50, cursor: Cursor = None
) -> Page[ReportSummary]:
    stmt = select(Report)
    if alert_id is not None:
        stmt = stmt.where(Report.alert_id == alert_id)
    stmt = paginate(stmt, Report.created_at, Report.id, cursor, limit, uuid.UUID)
    rows = list((await db.execute(stmt)).scalars())
    kept, nxt = next_cursor(rows, limit, lambda r: r.created_at, lambda r: r.id)
    return Page[ReportSummary](
        items=[
            ReportSummary(
                id=r.id,
                alert_id=r.alert_id,
                run_id=r.run_id,
                title=r.title,
                created_by=r.created_by,
                created_at=r.created_at.timestamp(),
            )
            for r in kept
        ],
        next_cursor=nxt,
    )


@reports.get("/{report_id}", response_model=ReportOut, summary="One report")
async def get_report(report_id: uuid.UUID, db: Db) -> ReportOut:
    r = await db.get(Report, report_id)
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="report not found")
    return report_out(r)


@audit_log.get("", response_model=Page[AuditOut], summary="Audit log, newest first (admin)")
async def list_audit(
    db: Db,
    action: Annotated[str | None, Query(max_length=64)] = None,
    actor_id: uuid.UUID | None = None,
    target_type: Annotated[str | None, Query(max_length=32)] = None,
    target_id: Annotated[str | None, Query(max_length=64)] = None,
    since: Epoch = None,
    until: Epoch = None,
    limit: Limit = 100,
    cursor: Cursor = None,
) -> Page[AuditOut]:
    stmt = select(AuditLog)
    if action is not None:
        stmt = stmt.where(AuditLog.action == action)
    if actor_id is not None:
        stmt = stmt.where(AuditLog.actor_id == actor_id)
    if target_type is not None:
        stmt = stmt.where(AuditLog.target_type == target_type)
    if target_id is not None:
        stmt = stmt.where(AuditLog.target_id == target_id)
    if since is not None:
        stmt = stmt.where(AuditLog.ts >= dt(since))
    if until is not None:
        stmt = stmt.where(AuditLog.ts <= dt(until))
    stmt = paginate(stmt, AuditLog.ts, AuditLog.id, cursor, limit, int)
    rows = list((await db.execute(stmt)).scalars())
    kept, nxt = next_cursor(rows, limit, lambda r: r.ts, lambda r: r.id)
    return Page[AuditOut](
        items=[
            AuditOut(
                id=r.id,
                ts=r.ts.timestamp(),
                actor=r.actor,
                actor_id=r.actor_id,
                action=r.action,
                target_type=r.target_type,
                target_id=r.target_id,
                reason=r.reason,
                ip=r.ip,
                request_id=r.request_id,
                data=r.data,
            )
            for r in kept
        ],
        next_cursor=nxt,
    )
