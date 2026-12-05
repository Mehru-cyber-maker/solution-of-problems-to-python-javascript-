"""The approval sweep (ADR-0008), every ``APPROVAL_SWEEP_S`` seconds:

1. expire pending approvals and active blocks whose time has passed (audited as ``system``);
2. publish any ``mav:control`` entries still in the outbox (Redis was down at decision time);
3. publish a ``mav:settings`` snapshot if one is due (at start-up, or after a failed publish).

Each step is independent: a failure is logged and the next tick tries again.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from app import approvals
from app import settings_registry as reg
from app.deps import AppState

log = logging.getLogger("backend.jobs")


@dataclass
class SweepResult:
    expired_approvals: list[str] = field(default_factory=list)
    expired_blocks: list[str] = field(default_factory=list)
    controls_published: int = 0
    settings_published: bool | None = None  # None: no snapshot was due
    errors: list[str] = field(default_factory=list)


async def sweep_once(state: AppState) -> SweepResult:
    out = SweepResult()
    try:
        async with state.sessions() as db, db.begin():
            swept = await approvals.expire_due(db, state, float(state.clock()))
        out.expired_approvals = [str(i) for i in swept.approvals]
        out.expired_blocks = [str(i) for i in swept.blocks]
    except Exception as exc:
        out.errors.append(f"expiry: {exc}"[:200])
        log.warning("approval expiry failed", extra={"error": str(exc)[:200]})
    out.controls_published = await approvals.publish_controls(state)
    try:
        async with state.sessions() as db:
            state.metrics.controls_unpublished.set(await approvals.unpublished_controls(db))
    except Exception as exc:
        out.errors.append(f"outbox gauge: {exc}"[:200])
    if state.settings_dirty:
        out.settings_published = await reg.publish_snapshot(state)
    if out.expired_approvals or out.expired_blocks or out.controls_published:
        log.info(
            "sweep",
            extra={
                "expired_approvals": len(out.expired_approvals),
                "expired_blocks": len(out.expired_blocks),
                "controls_published": out.controls_published,
            },
        )
    return out


async def run_sweeper(state: AppState) -> None:
    while True:
        try:
            await sweep_once(state)
        except Exception:  # never let the loop die
            log.exception("sweep failed")
        await asyncio.sleep(state.cfg.sweep_interval_s)
