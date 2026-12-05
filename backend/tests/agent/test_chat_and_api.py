"""FR-47, FR-40: chat mode (tools, cited answers, history, outage) and the ``/api/agent`` endpoints,
plus the automatic trigger: one investigation per alert, however often it is delivered."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

from sqlalchemy import func, select

from agent.llm.base import LlmRequest, ToolResultsTurn
from agent.llm.scripted import DownLlm, ScriptedLlm, reply
from agent.service import AgentService, AlertTrigger
from agent.tools.backend import DbToolBackend
from agent.tools.models import BundleModelProvider
from app.db.models import AgentRun, AuditLog
from dronenet_common import MavMessage, streams
from tests.agent.conftest import MINI_CTX
from tests.agent.support import AGENT_CFG, analyst, build_agent, seed_attack
from tests.conftest import Api
from tests.factories import make_alert, xadd


def _stats_ref(req: LlmRequest) -> str:
    """The ref of the latest tool result the model was shown (R<n>)."""
    for turn in reversed(req.turns):
        if isinstance(turn, ToolResultsTurn):
            return turn.results[-1].content.split('ref="', 1)[1].split('"', 1)[0]
    raise AssertionError("no tool result")


def _chatty(until: float, answer_text: str = "") -> ScriptedLlm:
    def chat(req: LlmRequest, k: int):  # type: ignore[no-untyped-def]
        if k == 0:
            args = {"drone_id": 1, "seconds": 60.0, "until": until}
            return reply("Looking.", calls=[("get_traffic_stats", args)])
        return reply(answer_text or f"Drone 1 had 3 sender endpoints [{_stats_ref(req)}].")

    return analyst(chat=chat)


async def test_chat_uses_tools_and_cites_and_keeps_history(
    api: Api, mini_model_dir: Path, mini_entries: list[tuple[str, MavMessage]]
) -> None:
    _, alert = await seed_attack(api, mini_entries)
    llm = _chatty(alert.ts)
    agent, _ = build_agent(api, mini_model_dir, llm)
    out = await agent.chat("How many senders talk to drone 1?", requested_by="user:a")
    assert out.status == "completed", out.answer
    assert out.answer.startswith("Drone 1 had 3 sender endpoints [R1]")
    assert out.checker is not None
    assert out.checker["ok"]
    nodes = {s.node for s in out.steps}
    assert {"receive_question", "answer", "check_answer"} <= nodes
    assert out.steps[-1].kind.value == "final"
    assert any(s.kind.value == "answer" for s in out.steps)

    # A follow-up in the same conversation carries the previous turn as history.
    llm2 = _chatty(alert.ts)
    agent2, _ = build_agent(api, mini_model_dir, llm2)
    await agent2.chat("And now?", requested_by="user:a", conversation_id=out.conversation_id)
    first = llm2.requests[0]
    texts = [getattr(t, "text", "") for t in first.turns]
    assert texts[0] == "How many senders talk to drone 1?"
    async with api.state.sessions() as db:
        runs = (await db.execute(select(AgentRun).where(AgentRun.mode == "chat"))).scalars().all()
    assert len(runs) == 2
    assert {r.conversation_id for r in runs} == {out.conversation_id}


async def test_an_uncited_invented_answer_is_revised_once_then_flagged(
    api: Api, mini_model_dir: Path, mini_entries: list[tuple[str, MavMessage]]
) -> None:
    _, alert = await seed_attack(api, mini_entries)
    llm = _chatty(alert.ts, "Drone 1 received 9,999 commands.")
    agent, _ = build_agent(api, mini_model_dir, llm)
    out = await agent.chat("How many commands?", requested_by="user:a")
    assert [r.purpose for r in llm.requests] == ["chat", "chat", "revise"]
    assert "⚠ Not verified by the citation checker" in out.answer
    assert out.checker is not None
    assert not out.checker["ok"]


async def test_chat_during_an_outage_says_so(api: Api, mini_model_dir: Path) -> None:
    agent, _ = build_agent(api, mini_model_dir, DownLlm())
    out = await agent.chat("Anything odd?", requested_by="user:a")
    assert out.status == "degraded"
    assert "could not" in out.answer.lower() or "unavailable" in out.answer.lower()


# ── HTTP API ────────────────────────────────────────────────────────────────────
def _service(api: Api, mini_model_dir: Path, llm: object) -> AgentService:
    tools = DbToolBackend(
        api.state, models=BundleModelProvider(mini_model_dir), feature_context=MINI_CTX
    )
    service = AgentService(api.state, cfg=AGENT_CFG, llm=llm, tools=tools)  # type: ignore[arg-type]
    api.state.agent = service
    return service


async def test_post_runs_starts_a_background_investigation_and_audits_it(
    api: Api,
    mini_model_dir: Path,
    mini_entries: list[tuple[str, MavMessage]],
    analyst_h: dict[str, str],
) -> None:
    _, alert = await seed_attack(api, mini_entries)
    service = _service(api, mini_model_dir, analyst())
    r = await api.client.post(
        "/api/agent/runs", json={"alert_id": str(alert.alert_id)}, headers=analyst_h
    )
    assert r.status_code == 202, r.text
    run_id = r.json()["run_id"]
    assert r.json()["status"] == "running"
    await asyncio.gather(*service.tasks)
    got = await api.client.get(f"/api/agent/runs/{run_id}", headers=analyst_h)
    assert got.status_code == 200
    body = got.json()
    assert (body["status"], body["decision"], body["trigger"]) == (
        "completed",
        "block_sender",
        "manual",
    )
    assert body["llm_calls"] == 2
    assert body["report_id"]
    steps = await api.client.get(f"/api/agent/runs/{run_id}/steps", headers=analyst_h)
    assert steps.status_code == 200
    listed = await api.client.get(
        "/api/agent/runs", params={"alert_id": str(alert.alert_id)}, headers=analyst_h
    )
    assert [x["run_id"] for x in listed.json()["items"]] == [run_id]
    async with api.state.sessions() as db:
        actions = (await db.execute(select(AuditLog.action))).scalars().all()
    assert "agent.investigate" in actions

    missing = await api.client.post(
        "/api/agent/runs", json={"alert_id": str(uuid.uuid4())}, headers=analyst_h
    )
    assert missing.status_code == 404


async def test_post_chat_and_errors(
    api: Api,
    mini_model_dir: Path,
    mini_entries: list[tuple[str, MavMessage]],
    analyst_h: dict[str, str],
) -> None:
    _, alert = await seed_attack(api, mini_entries)
    api.state.agent = None
    r = await api.client.post("/api/agent/chat", json={"question": "hi"}, headers=analyst_h)
    assert r.status_code == 503  # the agent is not running
    _service(api, mini_model_dir, _chatty(alert.ts))
    r = await api.client.post(
        "/api/agent/chat",
        json={"question": "How many senders?", "alert_id": str(alert.alert_id)},
        headers=analyst_h,
    )
    assert r.status_code == 200, r.text
    assert r.json()["answer"].startswith("Drone 1 had 3 sender endpoints")
    assert r.json()["usage"]["llm_calls"] == 2
    bad = await api.client.post(
        "/api/agent/chat",
        json={"question": "x", "alert_id": str(uuid.uuid4())},
        headers=analyst_h,
    )
    assert bad.status_code == 404
    empty = await api.client.post("/api/agent/chat", json={"question": ""}, headers=analyst_h)
    assert empty.status_code == 422
    anon = await api.client.post("/api/agent/chat", json={"question": "hi"})
    assert anon.status_code == 401


# ── automatic trigger ───────────────────────────────────────────────────────────
async def test_trigger_starts_one_investigation_per_alert_even_when_redelivered(  # type: ignore[no-untyped-def]
    api: Api, mini_model_dir: Path, mini_entries: list[tuple[str, MavMessage]], redis
) -> None:
    api.state.redis = redis
    _, alert = await seed_attack(api, mini_entries)
    normal = make_alert(["1-0"], attack_type="normal", score=0.1, shap_top_features=[])
    service = _service(api, mini_model_dir, analyst())
    trigger = AlertTrigger(service)
    await trigger.ensure_group()
    for a in (alert, alert, normal):  # the same alert delivered twice (at-least-once)
        await xadd(redis, streams.ALERTS, a)
    while await trigger.run_once() > 0:
        pass
    await asyncio.gather(*service.tasks)
    # A second trigger instance (e.g. after a restart) re-reading the stream adds nothing.
    other = AlertTrigger(service)
    await redis.xgroup_setid(streams.ALERTS, "agent", "0")
    while await other.run_once() > 0:
        pass
    await asyncio.gather(*service.tasks)
    async with api.state.sessions() as db:
        runs = (await db.execute(select(AgentRun))).scalars().all()
        n_auto = (
            await db.execute(select(func.count()).where(AgentRun.trigger == "auto"))
        ).scalar_one()
    assert n_auto == 1
    assert [(r.alert_id, r.status, r.decision) for r in runs] == [
        (alert.alert_id, "completed", "block_sender")
    ]
    pending = await redis.xpending(streams.ALERTS, "agent")
    assert pending["pending"] == 0


async def test_trigger_isolating_a_poison_alert_still_investigates_the_others(  # type: ignore[no-untyped-def]
    api: Api, mini_model_dir: Path, mini_entries: list[tuple[str, MavMessage]], redis
) -> None:
    """Entry-by-entry mode (docs/review.md B-2): runs start only for committed alerts."""
    api.state.redis = redis
    _, alert = await seed_attack(api, mini_entries)
    poison = make_alert(["1-0"])
    service = _service(api, mini_model_dir, analyst())
    trigger = AlertTrigger(service)
    handle = trigger.handler

    async def picky(db, entries):  # type: ignore[no-untyped-def]
        if any(a.alert_id == poison.alert_id for _sid, a in entries):
            raise ValueError("the database refuses this one")
        await handle(db, entries)

    trigger.handler = picky
    await trigger.ensure_group()
    await xadd(redis, streams.ALERTS, poison)
    await xadd(redis, streams.ALERTS, alert)
    await redis.xreadgroup("agent", trigger.consumer, {streams.ALERTS: ">"})  # delivered, unacked
    assert await trigger.run_once(pending=True, isolate=True) == 2
    await asyncio.gather(*service.tasks)
    async with api.state.sessions() as db:
        runs = (await db.execute(select(AgentRun))).scalars().all()
    assert [(r.alert_id, r.status) for r in runs] == [(alert.alert_id, "completed")]
    assert (await redis.xpending(streams.ALERTS, "agent"))["pending"] == 0
    metrics = api.state.metrics.render().decode()
    assert 'backend_stream_entries_dead_lettered_total{stream="mav:alerts"} 1.0' in metrics
