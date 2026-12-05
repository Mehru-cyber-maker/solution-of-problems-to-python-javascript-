"""Approvals, blocks and ``mav:control`` entries (FR-31, FR-32, FR-33, NFR-15; ADR-0008).

- Analysts and admins read everything here and may *request* a block for an alert; the target is
  always computed from the alert's evidence (``app.approvals.request_block``).
- Only admins decide (approve / reject, reason required), unblock or renew. Approving writes the
  block and its ``mav:control`` entry in one transaction; the entry is then published (outbox), so
  the sensor drops the sender within about a second. If Redis is down the decision still stands,
  ``published`` is false and the sweep retries.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app import approvals as wf
from app.api.pagination import Cursor, Limit, next_cursor, paginate
from app.api.schemas import (
    ApprovalDecisionIn,
    ApprovalDecisionOut,
    ApprovalOut,
    ApprovalRejectIn,
    ApprovalRequestIn,
    ApprovalRequestOut,
    BlockActionOut,
    BlockOut,
    BlockRenewIn,
    ControlOut,
    Page,
    SenderTarget,
)
from app.convert import approval_out, block_out, control_out
from app.db.models import Approval, Block, ControlEntry
from app.deps import (
    ADMIN_ONLY,
    AppState,
    CurrentAdmin,
    CurrentUser,
    Db,
    State,
    analyst_router,
    client_ip,
)
from app.ratelimit import limit

approvals = analyst_router(prefix="/api/approvals", tags=["approvals"])
controls = analyst_router(prefix="/api/controls", tags=["controls"])
blocks = analyst_router(prefix="/api/blocks", tags=["blocks"])

ApprovalLimit = Depends(limit("approvals"))
CONFLICT = "a concurrent decision changed this record; reload and try again"
UNREACHABLE = wf.Refused(500, "decision returned nothing")


def _refuse(r: wf.Refused) -> HTTPException:
    return HTTPException(r.status, detail=r.detail)


async def _published_control(state: AppState, control_id: uuid.UUID) -> ControlOut:
    """Publish the outbox (in order) and return the control as it is now."""
    await wf.publish_controls(state)
    async with state.sessions() as db:
        row = await db.get(ControlEntry, control_id)
        if row is None:  # committed before this call; cannot happen
            raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, detail="control lost")
        return control_out(row)


# ── approvals ────────────────────────────────────────────────────────────────────────────────────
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


@approvals.post(
    "",
    response_model=ApprovalRequestOut,
    summary="Request a block of the alert's evidence sender (analyst or admin; audited)",
    dependencies=[ApprovalLimit],
)
async def request_approval(
    body: ApprovalRequestIn, principal: CurrentUser, request: Request, state: State
) -> ApprovalRequestOut:
    async with state.sessions() as db, db.begin():
        try:
            req = await wf.request_block(
                db,
                state,
                alert_id=body.alert_id,
                requested_by=wf.user_requester(principal),
                actor=principal.actor,
                actor_id=principal.user_id,
                reason=body.reason,
                now=state.clock(),
                ip=client_ip(request),
            )
        except LookupError as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="alert not found") from exc
        if req.outcome == "refused" or req.approval is None or req.target is None:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=req.detail)
        return ApprovalRequestOut(
            outcome=req.outcome,  # type: ignore[arg-type]
            detail=req.detail,
            target=SenderTarget(**req.target),
            target_evidence=req.target_evidence,
            approval=approval_out(req.approval),
        )


@approvals.post(
    "/{approval_id}/approve",
    response_model=ApprovalDecisionOut,
    summary="Approve a pending block (admin, reason required): writes mav:control",
    dependencies=[Depends(ADMIN_ONLY), ApprovalLimit],
)
async def approve(
    approval_id: uuid.UUID,
    body: ApprovalDecisionIn,
    principal: CurrentAdmin,
    request: Request,
    state: State,
) -> ApprovalDecisionOut:
    try:
        # A refusal is returned, not raised, so what it recorded (an expiry, an audited four-eyes
        # refusal) is committed before the error is answered.
        async with state.sessions() as db, db.begin():
            got = await wf.approve(
                db,
                state,
                approval_id=approval_id,
                principal=principal,
                reason=body.reason,
                now=state.clock(),
                ip=client_ip(request),
            )
            out = None
            if not isinstance(got, wf.Refused):
                out = ApprovalDecisionOut(
                    approval=approval_out(got.approval),
                    block=block_out(got.block) if got.block else None,
                )
                control_id = got.control.control_id if got.control else None
    except IntegrityError as exc:  # e.g. two approvals for one sender decided at the same time
        raise HTTPException(status.HTTP_409_CONFLICT, detail=CONFLICT) from exc
    if isinstance(got, wf.Refused) or out is None:
        raise _refuse(got if isinstance(got, wf.Refused) else UNREACHABLE)
    if control_id is not None:
        out.control = await _published_control(state, control_id)
        out.published = out.control.stream_id is not None
    return out


@approvals.post(
    "/{approval_id}/reject",
    response_model=ApprovalDecisionOut,
    summary="Reject a pending request (admin, reason required); nothing is blocked",
    dependencies=[Depends(ADMIN_ONLY), ApprovalLimit],
)
async def reject(
    approval_id: uuid.UUID,
    body: ApprovalRejectIn,
    principal: CurrentAdmin,
    request: Request,
    state: State,
) -> ApprovalDecisionOut:
    async with state.sessions() as db, db.begin():
        got = await wf.reject(
            db,
            state,
            approval_id=approval_id,
            principal=principal,
            reason=body.reason,
            alert_status=body.alert_status,
            now=state.clock(),
            ip=client_ip(request),
        )
        out = (
            None
            if isinstance(got, wf.Refused)
            else ApprovalDecisionOut(approval=approval_out(got.approval))
        )
    if isinstance(got, wf.Refused) or out is None:
        raise _refuse(got if isinstance(got, wf.Refused) else UNREACHABLE)
    return out


# ── controls ─────────────────────────────────────────────────────────────────────────────────────
@controls.get("", response_model=Page[ControlOut], summary="mav:control entries, newest first")
async def list_controls(db: Db, limit: Limit = 50, cursor: Cursor = None) -> Page[ControlOut]:
    stmt = paginate(
        select(ControlEntry), ControlEntry.ts, ControlEntry.control_id, cursor, limit, uuid.UUID
    )
    rows = list((await db.execute(stmt)).scalars())
    kept, nxt = next_cursor(rows, limit, lambda r: r.ts, lambda r: r.control_id)
    return Page[ControlOut](items=[control_out(r) for r in kept], next_cursor=nxt)


# ── blocks ───────────────────────────────────────────────────────────────────────────────────────
@blocks.get("", response_model=Page[BlockOut], summary="Blocks, newest first (filter: status)")
async def list_blocks(
    db: Db,
    status_: Annotated[
        str | None, Query(alias="status", pattern="^(active|unblocked|expired)$")
    ] = None,
    limit: Limit = 50,
    cursor: Cursor = None,
) -> Page[BlockOut]:
    stmt = select(Block)
    if status_ is not None:
        stmt = stmt.where(Block.status == status_)
    stmt = paginate(stmt, Block.created_at, Block.id, cursor, limit, uuid.UUID)
    rows = list((await db.execute(stmt)).scalars())
    kept, nxt = next_cursor(rows, limit, lambda r: r.created_at, lambda r: r.id)
    return Page[BlockOut](items=[block_out(r) for r in kept], next_cursor=nxt)


@blocks.get("/{block_id}", response_model=BlockOut, summary="One block")
async def get_block(block_id: uuid.UUID, db: Db) -> BlockOut:
    row = await db.get(Block, block_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="block not found")
    return block_out(row)


@blocks.post(
    "/{block_id}/unblock",
    response_model=BlockActionOut,
    summary="Unblock now (admin, reason required): writes unblock_sender",
    dependencies=[Depends(ADMIN_ONLY), ApprovalLimit],
)
async def unblock(
    block_id: uuid.UUID,
    body: ApprovalDecisionIn,
    principal: CurrentAdmin,
    request: Request,
    state: State,
) -> BlockActionOut:
    async with state.sessions() as db, db.begin():
        got = await wf.unblock(
            db,
            state,
            block_id=block_id,
            principal=principal,
            reason=body.reason,
            now=state.clock(),
            ip=client_ip(request),
        )
        done = None if isinstance(got, wf.Refused) else (block_out(got[0]), got[1].control_id)
    if isinstance(got, wf.Refused) or done is None:
        raise _refuse(got if isinstance(got, wf.Refused) else UNREACHABLE)
    control = await _published_control(state, done[1])
    return BlockActionOut(block=done[0], control=control, published=control.stream_id is not None)


@blocks.post(
    "/{block_id}/renew",
    response_model=BlockActionOut,
    summary="Extend an active block (admin, reason required): writes block_sender",
    dependencies=[Depends(ADMIN_ONLY), ApprovalLimit],
)
async def renew(
    block_id: uuid.UUID,
    body: BlockRenewIn,
    principal: CurrentAdmin,
    request: Request,
    state: State,
) -> BlockActionOut:
    async with state.sessions() as db, db.begin():
        got = await wf.renew(
            db,
            state,
            block_id=block_id,
            principal=principal,
            reason=body.reason,
            minutes=body.minutes,
            now=state.clock(),
            ip=client_ip(request),
        )
        done = None if isinstance(got, wf.Refused) else (block_out(got[0]), got[1].control_id)
    if isinstance(got, wf.Refused) or done is None:
        raise _refuse(got if isinstance(got, wf.Refused) else UNREACHABLE)
    control = await _published_control(state, done[1])
    return BlockActionOut(block=done[0], control=control, published=control.stream_id is not None)
