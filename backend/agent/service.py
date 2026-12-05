"""The agent inside the backend process: trigger, concurrency, API entry points.

- :class:`AlertTrigger` reads ``mav:alerts`` with its own consumer group ``agent`` and starts one
  automatic investigation per new ``alert_id`` (FR-41). The ``agent_runs`` row is inserted in the
  same transaction that precedes the ``XACK``; the partial unique index makes redelivery and the ML
  service's alert re-publications no-ops. The alert row is written by the ``backend`` consumer
  group, so the trigger waits for it (``AGENT_ALERT_WAIT_S``).
- :class:`AgentService` limits concurrent runs (``AGENT_CONCURRENCY``), tracks their tasks, and on
  start marks runs interrupted by a crash as failed.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy.dialects.postgresql import insert

from agent.config import AgentConfig
from agent.flood import FLOODING
from agent.llm import build_llm
from agent.llm.base import LlmClient
from agent.llm.guard import Scrubber
from agent.prompts import PROMPT_VERSION
from agent.runner import RunOutcome, SentinelAgent
from agent.steps import DbStepSink, FallbackStepSink, SinkNotConfigured, StepSink
from agent.store import DbAgentStore, RunRecord
from agent.tools import ToolBackend
from app.consumers import Entry, StreamConsumer
from app.convert import dt
from app.db.models import AgentRun
from app.deps import AppState
from dronenet_common import AgentStep, Alert, streams

log = logging.getLogger("backend.agent")

TRIGGER_GROUP = "agent"
AUTO_ACTOR = "system"
_DEFAULT: Any = object()


class LazyRedisStepSink:
    """Publishes to ``agent:steps`` through the app's Redis client (created in the lifespan)."""

    def __init__(self, state: AppState) -> None:
        self.state = state

    async def write(self, step: AgentStep) -> None:
        if self.state.redis is None:
            raise SinkNotConfigured("no Redis client")
        await self.state.redis.xadd(
            streams.AGENT_STEPS,
            streams.encode_entry(step),
            maxlen=streams.MAXLEN[streams.AGENT_STEPS],
            approximate=True,
        )


class AgentService:
    def __init__(
        self,
        state: AppState,
        *,
        cfg: AgentConfig | None = None,
        llm: LlmClient | None = _DEFAULT,
        tools: ToolBackend | None = None,
        sink: StepSink | None = None,
    ) -> None:
        from agent.tools.backend import DbToolBackend

        self.state = state
        self.cfg = cfg or AgentConfig.from_env()
        self.store = DbAgentStore(state.sessions, state.clock)
        self.tools: Any = tools or DbToolBackend(state, flood=self.cfg.flood)
        self.llm = build_llm(self.cfg) if llm is _DEFAULT else llm
        self.sink = sink or FallbackStepSink(LazyRedisStepSink(state), DbStepSink(state.sessions))
        self.agent = SentinelAgent(
            cfg=self.cfg,
            tools=self.tools,
            store=self.store,
            llm=self.llm,
            sink=self.sink,
            protected=lambda: frozenset(getattr(self.tools, "protected_endpoints", frozenset())),
            clock=state.clock,
            scrubber=Scrubber.from_env(),
            metrics=state.metrics,
        )
        self.tasks: set[asyncio.Task[Any]] = set()
        self._sem: asyncio.Semaphore | None = None

    @property
    def sem(self) -> asyncio.Semaphore:
        if self._sem is None:
            self._sem = asyncio.Semaphore(self.cfg.concurrency)
        return self._sem

    async def _run(self, *, delay_s: float = 0.0, **kwargs: Any) -> RunOutcome | None:
        if delay_s > 0:  # ADR-0016: a held flooding alert; detection itself was not delayed
            await asyncio.sleep(delay_s)
        async with self.sem:
            try:
                return await self.agent.investigate(**kwargs)
            except Exception:
                log.exception(
                    "investigation task failed", extra={"run_id": str(kwargs.get("run_id"))}
                )
                return None

    def spawn_investigation(
        self,
        alert_id: uuid.UUID,
        *,
        trigger: str,
        requested_by: str,
        run_id: uuid.UUID,
        run_exists: bool = True,
        delay_s: float = 0.0,
    ) -> asyncio.Task[RunOutcome | None]:
        task = asyncio.create_task(
            self._run(
                delay_s=delay_s,
                alert_id=alert_id,
                trigger=trigger,
                requested_by=requested_by,
                run_id=run_id,
                run_exists=run_exists,
            ),
            name=f"agent:{run_id}",
        )
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def request_investigation(self, alert_id: uuid.UUID, *, requested_by: str) -> uuid.UUID:
        """A manual (re-)investigation: the run row now, the run in the background."""
        run_id = uuid.uuid4()
        await self.store.create_run(
            RunRecord(
                run_id=run_id,
                mode="investigation",
                trigger="manual",
                requested_by=requested_by,
                prompt_version=PROMPT_VERSION,
                alert_id=alert_id,
            )
        )
        self.spawn_investigation(
            alert_id, trigger="manual", requested_by=requested_by, run_id=run_id
        )
        return run_id

    def start(self) -> list[asyncio.Task[Any]]:
        tasks: list[asyncio.Task[Any]] = [
            asyncio.create_task(self.store.recover_interrupted(), name="agent:recover")
        ]
        if (
            self.cfg.auto_investigate
            and self.state.redis is not None
            and self.state.cfg.consumers_enabled
        ):
            trigger = AlertTrigger(self)
            tasks.append(asyncio.create_task(trigger.run(), name="agent:trigger"))
        return tasks

    async def aclose(self) -> None:
        for t in list(self.tasks):
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)


class AlertTrigger(StreamConsumer):
    def __init__(self, service: AgentService) -> None:
        super().__init__(service.state, streams.ALERTS, Alert, self._handle, group=TRIGGER_GROUP)
        self.service = service
        # alert_id -> (run_id, attack type) of the runs inserted during this run_once; only those
        # whose entry was committed are started (a rolled-back batch or a dead-lettered entry
        # starts nothing).
        self._new: dict[uuid.UUID, tuple[uuid.UUID, str]] = {}

    async def _handle(self, db: Any, entries: Sequence[Entry]) -> None:
        store = self.service.store
        for _sid, alert in entries:
            a: Alert = alert
            if a.attack_type.value == "normal":
                continue
            if not await store.wait_for_alert(a.alert_id, self.service.cfg.alert_wait_s):
                log.warning(
                    "alert never persisted; not investigating", extra={"alert_id": str(a.alert_id)}
                )
                continue
            run_id = uuid.uuid4()
            row = await db.execute(
                insert(AgentRun)
                .values(
                    run_id=run_id,
                    mode="investigation",
                    trigger="auto",
                    alert_id=a.alert_id,
                    requested_by=AUTO_ACTOR,
                    status="running",
                    prompt_version=PROMPT_VERSION,
                    started_at=dt(self.state.clock()),
                )
                .on_conflict_do_nothing()
                .returning(AgentRun.run_id)
            )
            if row.first() is not None:
                self._new[a.alert_id] = (run_id, a.attack_type.value)

    async def run_once(self, *, pending: bool = False, isolate: bool = False) -> int:
        self._new = {}
        n = await super().run_once(pending=pending, isolate=isolate)
        new, self._new = self._new, {}
        committed = {alert.alert_id for _sid, alert in self.committed}
        flood = self.service.cfg.flood
        for alert_id, (run_id, attack_type) in new.items():
            if alert_id in committed:  # committed and acknowledged: start the run
                self.service.spawn_investigation(
                    alert_id,
                    trigger="auto",
                    requested_by=AUTO_ACTOR,
                    run_id=run_id,
                    # ADR-0016: wait to see whether a flood is sustained before deciding on it
                    delay_s=flood.hold_s if attack_type == FLOODING else 0.0,
                )
        return n
