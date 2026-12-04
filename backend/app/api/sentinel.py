"""Sentinel agent endpoints (FR-41, FR-47): start investigations, chat, list runs.

Analysts and admins may start an investigation (it can only ever create a *pending* approval) and
chat (read-only tools). Rate limiting of chat is Phase 6 (ADR-0006).
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Depends, HTTPException, Query, Request, status
from sqlalchemy import select

from agent.runner import AlertNotFound
from app import audit
from app.api.pagination import Cursor, Limit, next_cursor, paginate
from app.api.schemas import AgentRunOut, ChatIn, ChatOut, InvestigateIn, Page
from app.db.models import AgentRun
from app.db.models import Alert as AlertRow
from app.deps import CurrentUser, Db, State, analyst_router, client_ip
from app.ratelimit import limit

router = analyst_router(prefix="/api/agent", tags=["agent"])


def run_out(r: AgentRun) -> AgentRunOut:
    return AgentRunOut(
        run_id=r.run_id,
        mode=r.mode,  # type: ignore[arg-type]
        trigger=r.trigger,  # type: ignore[arg-type]
        alert_id=r.alert_id,
        conversation_id=r.conversation_id,
        requested_by=r.requested_by,
        status=r.status,  # type: ignore[arg-type]
        decision=r.decision,  # type: ignore[arg-type]
        prompt_version=r.prompt_version,
        provider=r.provider,
        model=r.model,
        llm_calls=r.llm_calls,
        tool_calls=r.tool_calls,
        input_tokens=r.input_tokens,
        output_tokens=r.output_tokens,
        cache_read_tokens=r.cache_read_tokens,
        cache_write_tokens=r.cache_write_tokens,
        cost_usd=None if r.cost_usd is None else float(r.cost_usd),
        degraded_reason=r.degraded_reason,
        checker=r.checker or {},
        report_id=r.report_id,
        started_at=r.started_at.timestamp(),
        finished_at=r.finished_at.timestamp() if r.finished_at else None,
    )


def _agent(state: State):  # type: ignore[no-untyped-def]
    if state.agent is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the agent is not running")
    return state.agent


@router.get("/runs", response_model=Page[AgentRunOut], summary="Agent runs, newest first")
async def list_runs(
    db: Db,
    mode: Annotated[str | None, Query(pattern="^(investigation|chat)$")] = None,
    status_: Annotated[
        str | None, Query(alias="status", pattern="^(running|completed|degraded|failed)$")
    ] = None,
    alert_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
    limit: Limit = 50,
    cursor: Cursor = None,
) -> Page[AgentRunOut]:
    stmt = select(AgentRun)
    if mode is not None:
        stmt = stmt.where(AgentRun.mode == mode)
    if status_ is not None:
        stmt = stmt.where(AgentRun.status == status_)
    if alert_id is not None:
        stmt = stmt.where(AgentRun.alert_id == alert_id)
    if conversation_id is not None:
        stmt = stmt.where(AgentRun.conversation_id == conversation_id)
    stmt = paginate(stmt, AgentRun.started_at, AgentRun.run_id, cursor, limit, uuid.UUID)
    rows = list((await db.execute(stmt)).scalars())
    kept, nxt = next_cursor(rows, limit, lambda r: r.started_at, lambda r: r.run_id)
    return Page[AgentRunOut](items=[run_out(r) for r in kept], next_cursor=nxt)


@router.get("/runs/{run_id}", response_model=AgentRunOut, summary="One agent run")
async def get_run(run_id: uuid.UUID, db: Db) -> AgentRunOut:
    row = await db.get(AgentRun, run_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    return run_out(row)


@router.post(
    "/runs",
    response_model=AgentRunOut,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Investigate an alert now (runs in the background; follow agent:steps)",
    dependencies=[Depends(limit("chat"))],  # spends LLM tokens like a chat turn
)
async def start_investigation(
    body: InvestigateIn, request: Request, principal: CurrentUser, db: Db, state: State
) -> AgentRunOut:
    service = _agent(state)
    if await db.get(AlertRow, body.alert_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "alert not found")
    run_id = await service.request_investigation(body.alert_id, requested_by=principal.actor)
    await audit.record(
        db,
        actor=principal.actor,
        actor_id=principal.user_id,
        action="agent.investigate",
        target_type="alert",
        target_id=body.alert_id,
        ip=client_ip(request),
        data={"run_id": str(run_id)},
    )
    await db.commit()
    row = await db.get(AgentRun, run_id)
    if row is None:  # pragma: no cover - inserted above
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "run not recorded")
    return run_out(row)


@router.post(
    "/chat",
    response_model=ChatOut,
    summary="Ask Sentinel (read-only tools, cited answers; rate-limited per user)",
    dependencies=[Depends(limit("chat"))],
)
async def chat(body: ChatIn, principal: CurrentUser, state: State) -> ChatOut:
    service = _agent(state)
    try:
        out = await service.agent.chat(
            body.question,
            requested_by=principal.actor,
            conversation_id=body.conversation_id,
            alert_id=body.alert_id,
        )
    except AlertNotFound as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "alert not found") from exc
    return ChatOut(
        run_id=out.run_id,
        conversation_id=out.conversation_id,
        answer=out.answer,
        status=out.status,  # type: ignore[arg-type]
        degraded_reason=out.degraded_reason,
        checker=out.checker,
        usage=out.usage,
        duration_s=round(out.duration_s, 3),
    )
