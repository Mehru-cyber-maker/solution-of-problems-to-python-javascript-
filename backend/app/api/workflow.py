"""Read access to approvals, controls, agent steps, reports, settings and the audit log.

Deciding approvals, publishing ``mav:control``, unblocking and editing settings are Phase 6; the
tables exist now so the agent's ``block_sender`` tool can create pending approvals (Phase 4).
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.pagination import Cursor, Limit, next_cursor, paginate
from app.api.schemas import (
    ApprovalOut,
    AuditOut,
    ControlOut,
    Page,
    ReportOut,
    ReportSummary,
    SenderTarget,
    SettingOut,
)
from app.api.traffic import Epoch
from app.convert import agent_step_contract, approval_out, dt
from app.db.models import AgentStepRow, Approval, AuditLog, ControlEntry, Report, Setting
from app.deps import Db, admin_router, analyst_router
from dronenet_common import AgentStep

approvals = analyst_router(prefix="/api/approvals", tags=["approvals"])
controls = analyst_router(prefix="/api/controls", tags=["controls"])
agent = analyst_router(prefix="/api/agent", tags=["agent"])
reports = analyst_router(prefix="/api/reports", tags=["reports"])
settings = analyst_router(prefix="/api/settings", tags=["settings"])
audit_log = admin_router(prefix="/api/audit", tags=["audit"])

MAX_RUN_STEPS = 2000


@approvals.get("", response_model=Page[ApprovalOut], summary="Approval requests, newest first")
async def list_approvals(
    db: Db,
    status_: Annotated[
        str | None, Query(alias="status", pattern="^(pending|approved|rejected|expired)$")
    ] = None,
    alert_id: uuid.UUID | None = None,
    limit: Limit = 50,
    cursor: Cursor = None,
) -> Page[ApprovalOut]:
    stmt = select(Approval)
    if status_ is not None:
        stmt = stmt.where(Approval.status == status_)
    if alert_id is not None:
        stmt = stmt.where(Approval.alert_id == alert_id)
    stmt = paginate(stmt, Approval.created_at, Approval.id, cursor, limit, uuid.UUID)
    rows = list((await db.execute(stmt)).scalars())
    kept, nxt = next_cursor(rows, limit, lambda r: r.created_at, lambda r: r.id)
    return Page[ApprovalOut](items=[approval_out(r) for r in kept], next_cursor=nxt)


@approvals.get("/{approval_id}", response_model=ApprovalOut, summary="One approval request")
async def get_approval(approval_id: uuid.UUID, db: Db) -> ApprovalOut:
    row = await db.get(Approval, approval_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="approval not found")
    return approval_out(row)


@controls.get("", response_model=Page[ControlOut], summary="Published mav:control entries")
async def list_controls(db: Db, limit: Limit = 50, cursor: Cursor = None) -> Page[ControlOut]:
    stmt = paginate(
        select(ControlEntry), ControlEntry.ts, ControlEntry.control_id, cursor, limit, uuid.UUID
    )
    rows = list((await db.execute(stmt)).scalars())
    kept, nxt = next_cursor(rows, limit, lambda r: r.ts, lambda r: r.control_id)
    return Page[ControlOut](
        items=[
            ControlOut(
                control_id=r.control_id,
                approval_id=r.approval_id,
                action=r.action,  # type: ignore[arg-type]
                match=SenderTarget(**r.match),
                ts=r.ts.timestamp(),
                expires_at=r.expires_at.timestamp(),
                stream_id=r.stream_id,
            )
            for r in kept
        ],
        next_cursor=nxt,
    )


class AgentRunOut(BaseModel):
    run_id: uuid.UUID
    mode: str
    started_at: float
    last_at: float
    steps: int
    last_kind: str


@agent.get("/runs", response_model=list[AgentRunOut], summary="Recent agent runs")
async def list_runs(
    db: Db, limit: Annotated[int, Query(ge=1, le=200)] = 50, since: Epoch = None
) -> list[AgentRunOut]:
    # One grouped query, then the last step's kind per run (index ix_agent_steps_run_seq).
    stmt = select(
        AgentStepRow.run_id,
        func.min(AgentStepRow.mode).label("mode"),
        func.min(AgentStepRow.ts).label("started"),
        func.max(AgentStepRow.ts).label("last"),
        func.count().label("steps"),
        func.max(AgentStepRow.seq).label("max_seq"),
    ).group_by(AgentStepRow.run_id)
    if since is not None:
        stmt = stmt.where(AgentStepRow.ts >= dt(since))
    rows = (await db.execute(stmt.order_by(func.max(AgentStepRow.ts).desc()).limit(limit))).all()
    out = []
    for r in rows:
        kind = (
            await db.execute(
                select(AgentStepRow.kind)
                .where(AgentStepRow.run_id == r.run_id, AgentStepRow.seq == r.max_seq)
                .limit(1)
            )
        ).scalar_one()
        out.append(
            AgentRunOut(
                run_id=r.run_id,
                mode=r.mode,
                started_at=r.started.timestamp(),
                last_at=r.last.timestamp(),
                steps=int(r.steps),
                last_kind=kind,
            )
        )
    return out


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
    return ReportOut(
        id=r.id,
        alert_id=r.alert_id,
        run_id=r.run_id,
        title=r.title,
        format=r.format,
        body=r.body,
        data=r.data,
        created_by=r.created_by,
        created_at=r.created_at.timestamp(),
    )


@settings.get("", response_model=list[SettingOut], summary="Admin settings (read-only here)")
async def list_settings(db: Db) -> list[SettingOut]:
    rows = (await db.execute(select(Setting).order_by(Setting.key))).scalars()
    return [
        SettingOut(
            key=s.key,
            value=s.value,
            description=s.description,
            updated_at=s.updated_at.timestamp(),
            updated_by=s.updated_by,
        )
        for s in rows
    ]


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
