"""Agent steps (FR-43): every step is a contract-valid ``agent:steps`` entry.

:class:`StepEmitter` numbers the steps of one run and hands them to a sink:

- :class:`RedisStepSink` publishes to ``agent:steps`` (the Phase 4 consumer persists them to the
  ``agent_steps`` table and ``/ws/live`` relays them);
- :class:`DbStepSink` writes the row directly (``ON CONFLICT DO NOTHING`` on ``step_id``);
- :class:`FallbackStepSink` tries Redis, then the database, so a Redis outage loses no step;
- :class:`MemoryStepSink` keeps them in a list (tests, evals).

Step ``data`` is scrubbed of secrets and e-mail addresses and bounded in size.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import Callable
from typing import Any, Protocol

from agent.llm.guard import Scrubber
from agent.untrusted import sanitize
from dronenet_common import SCHEMA_VERSION, AgentStep, streams

log = logging.getLogger("backend.agent.steps")

MAX_DATA_BYTES = 16_000
MAX_SUMMARY = 500


class StepSink(Protocol):
    async def write(self, step: AgentStep) -> None: ...


class MemoryStepSink:
    def __init__(self) -> None:
        self.steps: list[AgentStep] = []

    async def write(self, step: AgentStep) -> None:
        self.steps.append(step)


class RedisStepSink:
    def __init__(self, redis: Any) -> None:
        self.redis = redis

    async def write(self, step: AgentStep) -> None:
        await self.redis.xadd(
            streams.AGENT_STEPS,
            streams.encode_entry(step),
            maxlen=streams.MAXLEN[streams.AGENT_STEPS],
            approximate=True,
        )


class DbStepSink:
    def __init__(self, sessions: Any) -> None:
        self.sessions = sessions

    async def write(self, step: AgentStep) -> None:
        from sqlalchemy.dialects.postgresql import insert

        from app.convert import agent_step_row
        from app.db.models import AgentStepRow

        async with self.sessions() as db, db.begin():
            await db.execute(
                insert(AgentStepRow).on_conflict_do_nothing(), [agent_step_row(None, step)]
            )


class SinkNotConfigured(RuntimeError):  # noqa: N818 - a condition, not a failure
    """The primary sink is not set up (no Redis): use the fallback without a warning."""


class FallbackStepSink:
    def __init__(self, primary: StepSink, fallback: StepSink) -> None:
        self.primary = primary
        self.fallback = fallback

    async def write(self, step: AgentStep) -> None:
        try:
            await self.primary.write(step)
        except SinkNotConfigured:
            await self.fallback.write(step)
        except Exception:  # Redis down: persist directly so the step is not lost
            log.warning("agent step: primary sink failed, writing to the database")
            await self.fallback.write(step)


def _bounded(data: dict[str, Any], scrub: Scrubber) -> dict[str, Any]:
    clean = json.loads(scrub(json.dumps(sanitize(data, max_string=2000), default=str)))
    raw = json.dumps(clean)
    if len(raw) <= MAX_DATA_BYTES:
        return clean  # type: ignore[no-any-return]
    return {"truncated": True, "bytes": len(raw), "keys": sorted(clean)[:50]}


class StepEmitter:
    def __init__(
        self,
        run_id: uuid.UUID,
        mode: str,
        sink: StepSink,
        *,
        clock: Callable[[], float] = time.time,
        scrubber: Scrubber | None = None,
    ) -> None:
        self.run_id = run_id
        self.mode = mode
        self.sink = sink
        self.clock = clock
        self.scrub = scrubber or Scrubber([])
        self.seq = 0
        self.emitted: list[AgentStep] = []

    async def emit(
        self, node: str, kind: str, summary: str, data: dict[str, Any] | None = None
    ) -> AgentStep:
        summary = self.scrub(" ".join(summary.split())) or kind
        if len(summary) > MAX_SUMMARY:
            summary = summary[: MAX_SUMMARY - 1] + "…"
        step = AgentStep(
            schema_version=SCHEMA_VERSION,
            step_id=uuid.uuid4(),
            run_id=self.run_id,
            seq=self.seq,
            ts=self.clock(),
            mode=self.mode,  # type: ignore[arg-type]
            node=node,
            kind=kind,  # type: ignore[arg-type]
            summary=summary,
            data=_bounded(data or {}, self.scrub),
        )
        self.seq += 1
        self.emitted.append(step)
        try:
            await self.sink.write(step)
        except Exception:  # a lost step must not abort the investigation; it is still logged
            log.exception("agent step could not be written", extra={"run_id": str(self.run_id)})
        return step
