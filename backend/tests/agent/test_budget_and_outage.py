"""FR-46, NFR-11, Phase 5 acceptance: an LLM outage, a refusal or an exhausted budget still ends
with a deterministic, checker-verified report that recommends ``monitor``, quickly."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from sqlalchemy import select

from agent.config import AgentConfig
from agent.llm.base import LlmRefused, Usage
from agent.llm.scripted import DownLlm, reply
from app.db.models import AgentRun, Approval, Report, Setting
from app.db.models import Alert as AlertRow
from dronenet_common import MavMessage
from tests.agent.support import AGENT_CFG, analyst, build_agent, seed_attack
from tests.conftest import Api


async def _assert_deterministic_monitor(api: Api, out, reason: str) -> None:  # type: ignore[no-untyped-def]
    assert out is not None
    assert out.status == "degraded"
    assert out.decision == "monitor"
    assert out.degraded_reason is not None
    assert reason in out.degraded_reason
    assert out.report_id is not None
    assert out.checker is not None
    assert out.checker["ok"], out.checker["problems"]  # the fallback passes its own checker
    assert out.analysis is not None
    assert out.analysis["recommendation"] == "monitor"
    async with api.state.sessions() as db:
        assert (await db.execute(select(Approval))).first() is None  # never block unreviewed
        report = await db.get(Report, out.report_id)
        run = await db.get(AgentRun, out.run_id)
        alert = (await db.execute(select(AlertRow))).scalar_one()
    assert report is not None
    assert "deterministic fallback" in report.body
    assert run is not None
    assert (run.status, run.decision) == ("degraded", "monitor")
    assert alert.status == "open"
    assert out.steps[-1].kind.value == "final"
    assert {"receive_alert", "gather_evidence", "analyze", "decide", "write_report"} <= {
        s.node for s in out.steps
    }


async def test_llm_outage_still_produces_a_report_quickly(
    api: Api, mini_model_dir: Path, mini_entries: list[tuple[str, MavMessage]]
) -> None:
    _, alert = await seed_attack(api, mini_entries)
    agent, _ = build_agent(api, mini_model_dir, DownLlm())
    t0 = time.perf_counter()
    out = await agent.investigate(alert.alert_id)
    elapsed = time.perf_counter() - t0
    await _assert_deterministic_monitor(api, out, "unavailable")
    assert elapsed < 5.0  # NFR-11
    errors = [s for s in out.steps if s.kind.value == "error"]
    assert errors
    assert "LLM unavailable" in errors[0].summary


async def test_no_provider_configured_is_an_outage_too(
    api: Api, mini_model_dir: Path, mini_entries: list[tuple[str, MavMessage]]
) -> None:
    _, alert = await seed_attack(api, mini_entries)
    agent, _ = build_agent(api, mini_model_dir, None)
    out = await agent.investigate(alert.alert_id)
    await _assert_deterministic_monitor(api, out, "no LLM provider")


async def test_outage_mid_run_after_gathering(
    api: Api, mini_model_dir: Path, mini_entries: list[tuple[str, MavMessage]]
) -> None:
    from agent.llm.base import LlmUnavailable

    _, alert = await seed_attack(api, mini_entries)
    llm = analyst(lambda _r, _k: LlmUnavailable("connection reset"))
    agent, _ = build_agent(api, mini_model_dir, llm)
    out = await agent.investigate(alert.alert_id)
    await _assert_deterministic_monitor(api, out, "connection reset")
    assert len(llm.requests) == 2  # gather succeeded, analyze failed; no retry loop


async def test_refusal_degrades_to_the_deterministic_report(
    api: Api, mini_model_dir: Path, mini_entries: list[tuple[str, MavMessage]]
) -> None:
    _, alert = await seed_attack(api, mini_entries)
    llm = analyst(lambda _r, _k: LlmRefused("anthropic: refused (category cyber)"))
    agent, _ = build_agent(api, mini_model_dir, llm)
    out = await agent.investigate(alert.alert_id)
    await _assert_deterministic_monitor(api, out, "declined")


async def test_token_budget_exhaustion_stops_the_loop(
    api: Api, mini_model_dir: Path, mini_entries: list[tuple[str, MavMessage]]
) -> None:
    _, alert = await seed_attack(api, mini_entries)
    big = Usage(input_tokens=50_000, output_tokens=9_500)

    def gather(_r, _k):  # type: ignore[no-untyped-def]
        return reply("More.", calls=[("get_traffic_stats", {"drone_id": 1})], usage=big)

    llm = analyst(gather=gather)
    agent, _ = build_agent(api, mini_model_dir, llm)  # token budget 60,000
    out = await agent.investigate(alert.alert_id)
    await _assert_deterministic_monitor(api, out, "token budget exhausted")
    assert len(llm.requests) == 1
    guard = [s for s in out.steps if s.kind.value == "guardrail" and "budget" in s.summary]
    assert guard


async def test_step_budget_from_admin_settings_wins_over_env(
    api: Api, mini_model_dir: Path, mini_entries: list[tuple[str, MavMessage]]
) -> None:
    _, alert = await seed_attack(api, mini_entries)
    async with api.state.sessions() as db, db.begin():
        row = await db.get(Setting, "agent.max_steps")
        assert row is not None
        row.value = 1  # only the gather call fits
    llm = analyst()
    agent, _ = build_agent(api, mini_model_dir, llm, cfg=AgentConfig(**{**AGENT_CFG.__dict__}))
    out = await agent.investigate(alert.alert_id)
    await _assert_deterministic_monitor(api, out, "step budget exhausted (1 of 1 steps)")
    assert len(llm.requests) == 1


async def test_an_internal_error_still_writes_a_report(
    api: Api,
    mini_model_dir: Path,
    mini_entries: list[tuple[str, MavMessage]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent.graph as graph

    async def boom(_state):  # type: ignore[no-untyped-def]
        raise RuntimeError("decide exploded")

    monkeypatch.setattr(graph, "decide_node", boom)
    _, alert = await seed_attack(api, mini_entries)
    agent, _ = build_agent(api, mini_model_dir, analyst())  # graph compiled after the patch
    out = await agent.investigate(alert.alert_id)
    assert out is not None
    assert out.status == "failed"
    assert out.decision == "monitor"
    assert out.report_id is not None
    assert out.steps[-1].kind.value == "final"
    assert any(s.kind.value == "error" and "RuntimeError" in s.summary for s in out.steps)
    async with api.state.sessions() as db:
        assert (await db.execute(select(Approval))).first() is None
        run = await db.get(AgentRun, out.run_id)
    assert run is not None
    assert run.status == "failed"
