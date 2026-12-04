"""FR-43: agent steps are contract-valid, go to ``agent:steps`` (and on to the ``agent_steps`` table
via the backend consumer), and fall back to a direct database write when Redis is down."""

from __future__ import annotations

import uuid

from sqlalchemy import select

from agent.llm.guard import Scrubber
from agent.steps import DbStepSink, FallbackStepSink, MemoryStepSink, RedisStepSink, StepEmitter
from app.db.models import AgentStepRow
from dronenet_common import AgentStep, streams
from dronenet_common.schemas import validate
from tests.conftest import Api


class _Down:
    async def write(self, step: AgentStep) -> None:
        raise ConnectionError("redis down")


def _emitter(sink: object) -> StepEmitter:
    return StepEmitter(
        uuid.uuid4(), "investigation", sink, clock=lambda: 5.0, scrubber=Scrubber([])  # type: ignore[arg-type]
    )


async def test_steps_go_to_the_redis_stream_contract_valid(redis) -> None:  # type: ignore[no-untyped-def]
    em = _emitter(RedisStepSink(redis))
    await em.emit("receive_alert", "thought", "Investigating.", {"n": 1})
    await em.emit("decide", "decision", "Decision: monitor", {"action": "monitor"})
    entries = await redis.xrange(streams.AGENT_STEPS)
    assert len(entries) == 2
    decoded = [streams.decode_entry(AgentStep, fields) for _, fields in entries]
    assert [s.seq for s in decoded] == [0, 1]
    for s in decoded:
        validate("agent_step", s.model_dump(mode="json"))


async def test_redis_outage_falls_back_to_the_database_without_duplicates(api: Api) -> None:
    db_sink = DbStepSink(api.state.sessions)
    em = _emitter(FallbackStepSink(_Down(), db_sink))
    step = await em.emit("analyze", "analysis", "Analysis ready.", {})
    await db_sink.write(step)  # at-least-once: a replay of the same step is ignored
    async with api.state.sessions() as db:
        rows = (await db.execute(select(AgentStepRow))).scalars().all()
    assert [(r.step_id, r.seq, r.node) for r in rows] == [(step.step_id, 0, "analyze")]


async def test_a_failing_sink_never_aborts_the_run() -> None:
    em = _emitter(_Down())
    step = await em.emit("analyze", "error", "", {})
    assert step.summary == "error"  # empty summaries get the kind
    assert em.emitted == [step]
    ok = MemoryStepSink()
    await _emitter(ok).emit("analyze", "thought", "fine")
    assert len(ok.steps) == 1
