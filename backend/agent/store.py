"""What the agent reads and records outside the tools: alerts, run rows, limits, chat history.

:class:`AgentStore` is the interface the graph depends on; :class:`DbAgentStore` implements it over
PostgreSQL. Alert status changes made by the agent (``open`` → ``investigating`` → back to ``open``)
are bookkeeping, not security actions, and are audited like a human's.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from app import audit
from app.convert import alert_contract, dt
from app.db.models import AgentRun, Setting
from app.db.models import Alert as AlertRow
from dronenet_common import Alert

log = logging.getLogger("backend.agent.store")

INTERRUPTED_AFTER = timedelta(minutes=15)


@dataclass(frozen=True)
class Limits:
    max_steps: int
    token_budget: int


@dataclass
class RunRecord:
    run_id: uuid.UUID
    mode: str
    trigger: str
    requested_by: str
    prompt_version: str
    alert_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None
    question: str | None = None


class AgentStore(Protocol):
    async def get_alert(self, alert_id: uuid.UUID) -> Alert | None: ...
    async def limits(self, max_steps: int, token_budget: int) -> Limits: ...
    async def create_run(self, run: RunRecord) -> bool: ...
    async def finish_run(self, run_id: uuid.UUID, **fields: Any) -> None: ...
    async def set_alert_status(
        self, alert_id: uuid.UUID, *, expect: str, to: str, actor: str, reason: str
    ) -> bool: ...
    async def chat_history(
        self, conversation_id: uuid.UUID, limit: int
    ) -> list[tuple[str, str]]: ...


class DbAgentStore:
    def __init__(self, sessions: Any, clock: Any) -> None:
        self.sessions = sessions
        self.clock = clock

    async def get_alert(self, alert_id: uuid.UUID) -> Alert | None:
        async with self.sessions() as db:
            row = await db.get(AlertRow, alert_id)
            return None if row is None else alert_contract(row)

    async def wait_for_alert(self, alert_id: uuid.UUID, timeout_s: float) -> bool:
        """The backend consumer persists alerts independently; wait for this one to arrive."""
        deadline = self.clock() + timeout_s
        while True:
            async with self.sessions() as db:
                if await db.get(AlertRow, alert_id) is not None:
                    return True
            if self.clock() >= deadline:
                return False
            await asyncio.sleep(0.2)

    async def limits(self, max_steps: int, token_budget: int) -> Limits:
        """Admin settings win over the environment defaults (FR-35, FR-46)."""
        async with self.sessions() as db:
            rows = {
                r.key: r.value
                for r in (
                    await db.execute(
                        select(Setting).where(
                            Setting.key.in_(("agent.max_steps", "agent.token_budget"))
                        )
                    )
                ).scalars()
            }
        steps = rows.get("agent.max_steps")
        tokens = rows.get("agent.token_budget")
        return Limits(
            max_steps=int(steps) if isinstance(steps, int | float) and steps > 0 else max_steps,
            token_budget=(
                int(tokens) if isinstance(tokens, int | float) and tokens > 0 else token_budget
            ),
        )

    async def create_run(self, run: RunRecord) -> bool:
        """Insert the run row; False if an automatic run for this alert already exists."""
        stmt = (
            insert(AgentRun)
            .values(
                run_id=run.run_id,
                mode=run.mode,
                trigger=run.trigger,
                alert_id=run.alert_id,
                conversation_id=run.conversation_id,
                requested_by=run.requested_by,
                status="running",
                prompt_version=run.prompt_version,
                question=run.question,
                started_at=dt(self.clock()),
            )
            .on_conflict_do_nothing()
            .returning(AgentRun.run_id)
        )
        async with self.sessions() as db, db.begin():
            return (await db.execute(stmt)).first() is not None

    async def finish_run(self, run_id: uuid.UUID, **fields: Any) -> None:
        fields.setdefault("finished_at", dt(self.clock()))
        async with self.sessions() as db, db.begin():
            await db.execute(update(AgentRun).where(AgentRun.run_id == run_id).values(**fields))

    async def set_alert_status(
        self, alert_id: uuid.UUID, *, expect: str, to: str, actor: str, reason: str
    ) -> bool:
        async with self.sessions() as db, db.begin():
            row = await db.get(AlertRow, alert_id, with_for_update=True)
            if row is None or row.status != expect:
                return False
            row.status = to
            row.updated_at = dt(self.clock())
            await audit.record(
                db,
                actor=actor,
                action="alert.status",
                target_type="alert",
                target_id=alert_id,
                reason=reason,
                data={"from": expect, "to": to},
            )
        return True

    async def chat_history(self, conversation_id: uuid.UUID, limit: int) -> list[tuple[str, str]]:
        async with self.sessions() as db:
            rows = (
                await db.execute(
                    select(AgentRun.question, AgentRun.answer)
                    .where(
                        AgentRun.conversation_id == conversation_id,
                        AgentRun.mode == "chat",
                        AgentRun.answer.is_not(None),
                    )
                    .order_by(AgentRun.started_at.desc())
                    .limit(limit)
                )
            ).all()
        return [(str(q or ""), str(a or "")) for q, a in reversed(rows)]

    async def recover_interrupted(self) -> int:
        """Runs left ``running`` by a crash: mark them failed and reopen their alerts."""
        cutoff = dt(self.clock()) - INTERRUPTED_AFTER
        async with self.sessions() as db:
            stale = list(
                (
                    await db.execute(
                        select(AgentRun).where(
                            AgentRun.status == "running", AgentRun.started_at < cutoff
                        )
                    )
                ).scalars()
            )
        for run in stale:
            await self.finish_run(
                run.run_id, status="failed", degraded_reason="interrupted (backend restarted)"
            )
            if run.alert_id is not None and run.mode == "investigation":
                await self.set_alert_status(
                    run.alert_id,
                    expect="investigating",
                    to="open",
                    actor=f"agent:{run.run_id}",
                    reason="investigation interrupted",
                )
        if stale:
            log.warning("marked interrupted agent runs as failed", extra={"n": len(stale)})
        return len(stale)
