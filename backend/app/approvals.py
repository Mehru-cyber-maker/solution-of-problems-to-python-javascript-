"""Approval workflow, blocks and the ``mav:control`` outbox (FR-31, FR-32, FR-33, NFR-15; ADR-0008).

State machines::

    approval: pending ──approve──► approved   (creates a block + a block_sender control)
                      ├─reject───► rejected   (no control)
                      └─expire───► expired    (expires_at passed; never approvable again)
    block:    active  ──unblock──► unblocked  (an unblock_sender control)
                      ├─renew────► active     (a new block_sender control, later expires_at)
                      └─expire───► expired    (the sensor drops it on its own clock)

Rules this module enforces (the API only maps outcomes to HTTP):

- The block target is computed here from the alert's evidence packets (configured drone/GCS
  endpoints excluded) and stored on the approval; approving copies it, nothing else can change it.
  No LLM text is ever read (FR-32).
- Only :func:`approve`, :func:`unblock` and :func:`renew` create ``controls`` rows, in the same
  transaction as the decision; :func:`publish_controls` is the only code that writes
  ``mav:control``. Rows are published strictly in ``seq`` order under an advisory lock, so a later
  unblock can never reach the sensor before its block (transactional outbox).
- An approval past ``expires_at`` is marked expired when anyone touches it (and by the sweep);
  it can never be approved.
- Four-eyes (setting ``approvals.four_eyes``): whoever requested a block - directly, or by starting
  the manual agent run that requested it - cannot approve it.

Functions that refuse return :class:`Refused` instead of raising, so the caller can still commit
what the refusal recorded (an expiry, an audited four-eyes refusal) before answering.
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app import settings_registry as reg
from app.convert import dt
from app.db.models import AgentRun, Alert, Approval, Block, ControlEntry, Message
from app.deps import AppState, Principal
from dronenet_common import SCHEMA_VERSION, AlertStatus, Control, streams

log = logging.getLogger("backend.approvals")

CLOSED = (AlertStatus.RESOLVED.value, AlertStatus.DISMISSED.value)
MAX_EVIDENCE = 200
OUTBOX_LOCK = 1_578_627_191  # pg_advisory_xact_lock key: one outbox publisher at a time
OUTBOX_BATCH = 100
SWEEP_BATCH = 500
EXPIRED_REASON = "expired before a decision"


@dataclass(frozen=True)
class Refused:
    status: int  # HTTP status the API answers with
    detail: str


def user_requester(principal: Principal) -> str:
    return f"user:{principal.user_id}"


def known_endpoints(state: AppState) -> frozenset[tuple[str, int]]:
    """Configured drone and GCS endpoints (the sensor's ``SENSOR_*`` settings): never a target."""
    ctx = state.feature_context
    if ctx is None:
        from ml.config import MlConfig

        ctx = state.feature_context = MlConfig.from_env().feature_context()
    return frozenset(ctx.known_endpoints)


async def _settings(db: AsyncSession, state: AppState, *keys: str) -> dict[str, Any]:
    """Admin settings; ``APPROVAL_TTL_MIN`` / ``BLOCK_TTL_MIN`` apply only if a row is missing."""
    fallback = {
        "approvals.ttl_min": state.cfg.approval_ttl_min,
        "blocks.ttl_min": state.cfg.block_ttl_min,
    }
    return await reg.read(db, keys, fallback=fallback)


# ── requests ─────────────────────────────────────────────────────────────────────────────────────
@dataclass
class BlockRequest:
    outcome: Literal["pending_approval", "already_pending", "refused"]
    detail: str
    target: dict[str, Any] | None
    target_evidence: list[str]
    approval: Approval | None


async def evidence_messages(db: AsyncSession, ids: list[str]) -> list[Message]:
    """The stored evidence messages, in the order the alert cites them."""
    ids = ids[:MAX_EVIDENCE]
    rows = (await db.execute(select(Message).where(Message.msg_id.in_(ids)))).scalars()
    found = {r.msg_id: r for r in rows}
    return [found[i] for i in ids if i in found]


async def request_block(
    db: AsyncSession,
    state: AppState,
    *,
    alert_id: uuid.UUID,
    requested_by: str,
    actor: str,
    reason: str,
    now: float,
    actor_id: uuid.UUID | None = None,
    ip: str | None = None,
    run_id: uuid.UUID | None = None,
) -> BlockRequest:
    """Create a pending ``block_sender`` approval for the alert's evidence sender.

    Runs in the caller's transaction. Raises LookupError if the alert does not exist.
    """

    def refused(detail: str, target: dict[str, Any] | None = None) -> BlockRequest:
        return BlockRequest("refused", detail, target, [], None)

    protected = known_endpoints(state)
    # Row lock: concurrent requests for one alert are serialised (one pending approval).
    alert = await db.get(Alert, alert_id, with_for_update=True)
    if alert is None:
        raise LookupError(f"alert {alert_id} not found")
    if alert.status in CLOSED:
        return refused(f"alert is {alert.status}; nothing to block")
    evidence = await evidence_messages(db, list(alert.evidence_msg_ids))
    if not evidence:
        return refused("none of the alert's evidence messages are stored")
    suspects = [r for r in evidence if (str(r.src_ip), r.src_port) not in protected]
    if not suspects:
        return refused(
            "every evidence message comes from a configured drone or GCS endpoint; "
            "blocking it would cut a legitimate link"
        )
    senders = Counter((str(r.src_ip), r.src_port, r.sys_id) for r in suspects)
    (ip_, port, sys_id), _n = senders.most_common(1)[0]  # ties: first cited wins
    target = {"src_ip": ip_, "src_port": port, "sys_id": sys_id}
    target_evidence = [
        r.msg_id for r in suspects if (str(r.src_ip), r.src_port, r.sys_id) == (ip_, port, sys_id)
    ]
    active = await active_block_for(db, target)
    if active is not None and active.expires_at.timestamp() > now:
        # The sensor already drops this sender. A new request could never be approved (``approve``
        # refuses it too); an admin renews the existing block instead.
        return refused(
            f"this sender is already blocked (block {active.id}, until "
            f"{active.expires_at.isoformat()}); renew that block instead",
            target,
        )
    existing = (
        await db.execute(
            select(Approval)
            .where(
                Approval.alert_id == alert.alert_id,
                Approval.action == "block_sender",
                Approval.status == "pending",
                Approval.target == target,
            )
            .with_for_update()
        )
    ).scalar()
    if existing is not None and existing.expires_at.timestamp() > now:
        return BlockRequest(
            "already_pending",
            "an approval for this sender is already waiting for an admin",
            target,
            target_evidence,
            existing,
        )
    if existing is not None:  # lapsed before anyone decided
        await _expire_approval(db, existing, now, settle_alert=False)
    ttl_min = (await _settings(db, state, "approvals.ttl_min"))["approvals.ttl_min"]
    approval = Approval(
        id=uuid.uuid4(),
        alert_id=alert.alert_id,
        action="block_sender",
        target=target,
        evidence_msg_ids=target_evidence,
        status="pending",
        requested_by=requested_by,
        request_reason=reason,
        created_at=dt(now),
        expires_at=dt(now) + timedelta(minutes=int(ttl_min)),
    )
    db.add(approval)
    alert.status = AlertStatus.AWAITING_APPROVAL.value
    alert.updated_at = dt(now)
    await db.flush()
    await audit.record(
        db,
        actor=actor,
        actor_id=actor_id,
        action="approval.request",
        target_type="approval",
        target_id=approval.id,
        reason=reason,
        ip=ip,
        data={
            "alert_id": str(alert.alert_id),
            "action": "block_sender",
            "target": target,
            "evidence_msg_ids": target_evidence,
            "run_id": str(run_id) if run_id else None,
        },
    )
    state.metrics.approvals.labels("requested").inc()
    return BlockRequest(
        "pending_approval",
        "approval requested; an admin must approve before anything is blocked",
        target,
        target_evidence,
        approval,
    )


# ── decisions ────────────────────────────────────────────────────────────────────────────────────
@dataclass
class Decision:
    approval: Approval
    block: Block | None = None
    control: ControlEntry | None = None


async def _settle_alert(
    db: AsyncSession, alert_id: uuid.UUID | None, now: float, target: str
) -> str | None:
    """Move the alert to ``target`` once no pending approval is left for it; the new status."""
    if alert_id is None:
        return None
    alert = await db.get(Alert, alert_id, with_for_update=True)
    if alert is None or alert.status in CLOSED:
        return None
    pending = await db.scalar(
        select(func.count())
        .select_from(Approval)
        .where(Approval.alert_id == alert_id, Approval.status == "pending")
    )
    if pending:
        return None  # another request still waits for an admin
    if target == AlertStatus.OPEN.value and alert.status != AlertStatus.AWAITING_APPROVAL.value:
        return None  # "back to open" only undoes the approval wait
    alert.status = target
    alert.updated_at = dt(now)
    return target


async def _expire_approval(
    db: AsyncSession, a: Approval, now: float, *, settle_alert: bool = True
) -> None:
    a.status = "expired"
    a.decided_at = dt(now)
    a.reason = EXPIRED_REASON
    await db.flush()
    alert_status = (
        await _settle_alert(db, a.alert_id, now, AlertStatus.OPEN.value) if settle_alert else None
    )
    await audit.record(
        db,
        actor="system",
        action="approval.expire",
        target_type="approval",
        target_id=a.id,
        reason=EXPIRED_REASON,
        data={
            "alert_id": str(a.alert_id) if a.alert_id else None,
            "expired_at": a.expires_at.timestamp(),
            "alert_status": alert_status,
        },
    )


async def _locked_pending(
    db: AsyncSession, approval_id: uuid.UUID, now: float, verb: str
) -> Approval | Refused:
    a = await db.get(Approval, approval_id, with_for_update=True)
    if a is None:
        return Refused(404, "approval not found")
    if a.status != "pending":
        return Refused(409, f"approval is {a.status}; it can no longer be {verb}")
    if a.expires_at.timestamp() <= now:
        await _expire_approval(db, a, now)
        return Refused(
            409, f"approval expired at {a.expires_at.isoformat()}; it can no longer be {verb}"
        )
    return a


async def _four_eyes_conflict(db: AsyncSession, a: Approval, principal: Principal) -> str | None:
    if a.requested_by in (user_requester(principal), principal.actor):
        return "you requested this block"
    if a.requested_by.startswith("agent:"):
        try:
            run_id = uuid.UUID(a.requested_by.removeprefix("agent:"))
        except ValueError:
            return None
        run = await db.get(AgentRun, run_id)
        if (
            run is not None
            and run.trigger == "manual"
            and run.requested_by in (principal.actor, user_requester(principal))
        ):
            return "you started the agent run that requested this block"
    return None


def _match_clause(target: dict[str, Any]) -> Any:
    return (
        (Block.match["src_ip"].astext == str(target["src_ip"]))
        & (Block.match["src_port"].astext == str(int(target["src_port"])))
        & (Block.match["sys_id"].astext == str(int(target["sys_id"])))
    )


async def active_block_for(db: AsyncSession, target: dict[str, Any]) -> Block | None:
    return (
        await db.execute(select(Block).where(Block.status == "active", _match_clause(target)))
    ).scalar()


def _control(
    action: str, approval_id: uuid.UUID, block: Block, now: float, expires_at: float
) -> ControlEntry:
    return ControlEntry(
        control_id=uuid.uuid4(),
        approval_id=approval_id,
        block_id=block.id,
        action=action,
        match=dict(block.match),
        ts=dt(now),
        expires_at=dt(expires_at),
    )


async def approve(
    db: AsyncSession,
    state: AppState,
    *,
    approval_id: uuid.UUID,
    principal: Principal,
    reason: str,
    now: float,
    ip: str | None = None,
) -> Decision | Refused:
    got = await _locked_pending(db, approval_id, now, "approved")
    if isinstance(got, Refused):
        if got.status == 409 and "expired" in got.detail:
            state.metrics.approvals.labels("expired").inc()
        return got
    a = got
    if a.action != "block_sender":
        return Refused(409, f"unsupported action {a.action}")
    values = await _settings(db, state, "approvals.four_eyes", "blocks.ttl_min")
    if values["approvals.four_eyes"]:
        why = await _four_eyes_conflict(db, a, principal)
        if why is not None:
            await audit.record(
                db,
                actor=principal.actor,
                actor_id=principal.user_id,
                action="approval.refused",
                target_type="approval",
                target_id=a.id,
                reason=f"four-eyes rule: {why}",
                ip=ip,
                data={"rule": "approvals.four_eyes", "requested_by": a.requested_by},
            )
            state.metrics.approvals.labels("refused").inc()
            return Refused(403, f"four-eyes rule: {why}; another admin must approve it")
    target = dict(a.target)
    if (str(target["src_ip"]), int(target["src_port"])) in known_endpoints(state):
        return Refused(
            409, "the target is a configured drone or GCS endpoint; refusing to block it"
        )
    active = await active_block_for(db, target)
    if active is not None:
        return Refused(
            409,
            f"this sender is already blocked (block {active.id}, until "
            f"{active.expires_at.isoformat()}); renew that block instead",
        )
    ttl_min = int(values["blocks.ttl_min"])
    block = Block(
        id=uuid.uuid4(),
        approval_id=a.id,
        alert_id=a.alert_id,
        match=target,
        status="active",
        created_at=dt(now),
        expires_at=dt(now) + timedelta(minutes=ttl_min),
        renewals=0,
    )
    a.status = "approved"
    a.decided_by = principal.user_id
    a.reason = reason
    a.decided_at = dt(now)
    db.add(block)
    await db.flush()
    control = _control("block_sender", a.id, block, now, block.expires_at.timestamp())
    db.add(control)
    await db.flush()
    alert_status = await _settle_alert(db, a.alert_id, now, AlertStatus.RESOLVED.value)
    await audit.record(
        db,
        actor=principal.actor,
        actor_id=principal.user_id,
        action="approval.approve",
        target_type="approval",
        target_id=a.id,
        reason=reason,
        ip=ip,
        data={
            "alert_id": str(a.alert_id) if a.alert_id else None,
            "target": target,
            "block_id": str(block.id),
            "control_id": str(control.control_id),
            "expires_at": block.expires_at.timestamp(),
            "alert_status": alert_status,
            "requested_by": a.requested_by,
        },
    )
    state.metrics.approvals.labels("approved").inc()
    state.metrics.blocks.labels("created").inc()
    return Decision(a, block, control)


async def reject(
    db: AsyncSession,
    state: AppState,
    *,
    approval_id: uuid.UUID,
    principal: Principal,
    reason: str,
    alert_status: Literal["open", "dismissed"],
    now: float,
    ip: str | None = None,
) -> Decision | Refused:
    got = await _locked_pending(db, approval_id, now, "rejected")
    if isinstance(got, Refused):
        return got
    a = got
    a.status = "rejected"
    a.decided_by = principal.user_id
    a.reason = reason
    a.decided_at = dt(now)
    await db.flush()
    new_status = await _settle_alert(db, a.alert_id, now, alert_status)
    await audit.record(
        db,
        actor=principal.actor,
        actor_id=principal.user_id,
        action="approval.reject",
        target_type="approval",
        target_id=a.id,
        reason=reason,
        ip=ip,
        data={
            "alert_id": str(a.alert_id) if a.alert_id else None,
            "target": dict(a.target),
            "alert_status": new_status,
            "requested_by": a.requested_by,
        },
    )
    state.metrics.approvals.labels("rejected").inc()
    return Decision(a)


# ── blocks ───────────────────────────────────────────────────────────────────────────────────────
async def _expire_block(db: AsyncSession, b: Block) -> None:
    b.status = "expired"
    b.ended_at = b.expires_at  # when the sensor stopped enforcing it
    b.ended_by = "system"
    b.end_reason = "expired"
    await audit.record(
        db,
        actor="system",
        action="block.expire",
        target_type="block",
        target_id=b.id,
        reason="expired",
        data={"match": dict(b.match), "expired_at": b.expires_at.timestamp()},
    )


async def _locked_active(
    db: AsyncSession, state: AppState, block_id: uuid.UUID, now: float, verb: str
) -> Block | Refused:
    b = await db.get(Block, block_id, with_for_update=True)
    if b is None:
        return Refused(404, "block not found")
    if b.status != "active":
        return Refused(409, f"block is {b.status}; it can no longer be {verb}")
    if b.expires_at.timestamp() <= now:
        await _expire_block(db, b)
        state.metrics.blocks.labels("expired").inc()
        return Refused(409, f"block already expired at {b.expires_at.isoformat()}")
    return b


async def unblock(
    db: AsyncSession,
    state: AppState,
    *,
    block_id: uuid.UUID,
    principal: Principal,
    reason: str,
    now: float,
    ip: str | None = None,
) -> tuple[Block, ControlEntry] | Refused:
    got = await _locked_active(db, state, block_id, now, "unblocked")
    if isinstance(got, Refused):
        return got
    b = got
    # The contract needs expires_at > ts for every entry; an unblock carries the block's expiry.
    control = _control("unblock_sender", b.approval_id, b, now, b.expires_at.timestamp())
    b.status = "unblocked"
    b.ended_at = dt(now)
    b.ended_by = principal.actor
    b.end_reason = reason
    db.add(control)
    await db.flush()
    await audit.record(
        db,
        actor=principal.actor,
        actor_id=principal.user_id,
        action="block.unblock",
        target_type="block",
        target_id=b.id,
        reason=reason,
        ip=ip,
        data={"match": dict(b.match), "control_id": str(control.control_id)},
    )
    state.metrics.blocks.labels("unblocked").inc()
    return b, control


async def renew(
    db: AsyncSession,
    state: AppState,
    *,
    block_id: uuid.UUID,
    principal: Principal,
    reason: str,
    now: float,
    minutes: int | None = None,
    ip: str | None = None,
) -> tuple[Block, ControlEntry] | Refused:
    got = await _locked_active(db, state, block_id, now, "renewed")
    if isinstance(got, Refused):
        return got
    b = got
    if minutes is None:
        minutes = int((await _settings(db, state, "blocks.ttl_min"))["blocks.ttl_min"])
    new_expiry = dt(now) + timedelta(minutes=minutes)
    if new_expiry <= b.expires_at:
        return Refused(
            409,
            f"renewing for {minutes} min would not extend the block "
            f"(it already runs until {b.expires_at.isoformat()})",
        )
    previous = b.expires_at
    b.expires_at = new_expiry
    b.renewals += 1
    control = _control("block_sender", b.approval_id, b, now, new_expiry.timestamp())
    db.add(control)
    await db.flush()
    await audit.record(
        db,
        actor=principal.actor,
        actor_id=principal.user_id,
        action="block.renew",
        target_type="block",
        target_id=b.id,
        reason=reason,
        ip=ip,
        data={
            "match": dict(b.match),
            "from": previous.timestamp(),
            "to": new_expiry.timestamp(),
            "control_id": str(control.control_id),
        },
    )
    state.metrics.blocks.labels("renewed").inc()
    return b, control


# ── the sweep: expiry bookkeeping ────────────────────────────────────────────────────────────────
@dataclass
class Swept:
    approvals: list[uuid.UUID]
    blocks: list[uuid.UUID]


async def expire_due(db: AsyncSession, state: AppState, now: float) -> Swept:
    """Expire pending approvals and active blocks whose time has passed (actor ``system``).

    No control is written for an expired block: the sensor already stopped enforcing it at
    ``expires_at`` on its own clock, so a backend outage can never make a block last longer.
    """
    approvals = list(
        (
            await db.execute(
                select(Approval)
                .where(Approval.status == "pending", Approval.expires_at <= dt(now))
                .order_by(Approval.expires_at)
                .limit(SWEEP_BATCH)
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    for a in approvals:
        await _expire_approval(db, a, now)
        state.metrics.approvals.labels("expired").inc()
    blocks = list(
        (
            await db.execute(
                select(Block)
                .where(Block.status == "active", Block.expires_at <= dt(now))
                .order_by(Block.expires_at)
                .limit(SWEEP_BATCH)
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    for b in blocks:
        await _expire_block(db, b)
        state.metrics.blocks.labels("expired").inc()
    return Swept([a.id for a in approvals], [b.id for b in blocks])


# ── the outbox: the only writer of mav:control ───────────────────────────────────────────────────
def control_contract(row: ControlEntry) -> Control:
    return Control(
        schema_version=SCHEMA_VERSION,
        control_id=row.control_id,
        action=row.action,  # type: ignore[arg-type]
        approval_id=row.approval_id,
        match=row.match,  # type: ignore[arg-type]
        expires_at=row.expires_at.timestamp(),
        ts=row.ts.timestamp(),
    )


async def publish_controls(state: AppState) -> int:
    """Send every unpublished control to ``mav:control`` in ``seq`` order; how many were sent.

    Stops at the first Redis failure (the rest stay queued, still in order) and never raises:
    a decision is committed whether or not Redis is up, and the sweep retries every few seconds.
    """
    if state.redis is None:
        return 0
    sent = 0
    try:
        async with state.sessions() as db, db.begin():
            await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": OUTBOX_LOCK})
            rows = list(
                (
                    await db.execute(
                        select(ControlEntry)
                        .where(ControlEntry.stream_id.is_(None))
                        .order_by(ControlEntry.seq)
                        .limit(OUTBOX_BATCH)
                    )
                ).scalars()
            )
            for row in rows:
                entry = control_contract(row)
                try:
                    sid = await state.redis.xadd(
                        streams.CONTROL,
                        streams.encode_entry(entry),
                        maxlen=streams.MAXLEN[streams.CONTROL],
                        approximate=True,
                    )
                except Exception as exc:
                    state.metrics.control_publish_failures.inc()
                    log.warning(
                        "mav:control unavailable; the control stays queued",
                        extra={"control_id": str(row.control_id), "error": str(exc)[:200]},
                    )
                    break
                row.stream_id = sid.decode() if isinstance(sid, bytes) else str(sid)
                row.published_at = dt(state.clock())
                state.metrics.controls_published.labels(row.action).inc()
                log.info(
                    "control published",
                    extra={
                        "control_id": str(row.control_id),
                        "approval_id": str(row.approval_id),
                        "action": row.action,
                        "stream_id": row.stream_id,
                    },
                )
                sent += 1
    except Exception as exc:  # database trouble: the sweep tries again
        state.metrics.control_publish_failures.inc()
        log.warning("control outbox failed", extra={"error": str(exc)[:200]})
    return sent


async def unpublished_controls(db: AsyncSession) -> int:
    return int(
        await db.scalar(
            select(func.count()).select_from(ControlEntry).where(ControlEntry.stream_id.is_(None))
        )
        or 0
    )
