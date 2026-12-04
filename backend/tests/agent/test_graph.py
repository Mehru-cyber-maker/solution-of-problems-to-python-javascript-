"""FR-40/41/43, Phase 5 acceptance: every node of the investigation graph emits persisted steps, the
graph requests (never executes) a block, and the run is recorded with its cost."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select

from agent.graph import NODES
from agent.llm.scripted import reply
from agent.steps import DbStepSink
from app.db.models import AgentRun, AgentStepRow, Approval, AuditLog, Report
from app.db.models import Alert as AlertRow
from dronenet_common import MavMessage
from dronenet_common.schemas import validate
from tests.agent.support import ATTACKER, analyst, build_agent, seed_attack
from tests.conftest import Api


async def test_every_node_emits_steps_and_a_block_becomes_a_pending_approval(
    api: Api, mini_model_dir: Path, mini_entries: list[tuple[str, MavMessage]]
) -> None:
    _, alert = await seed_attack(api, mini_entries)
    llm = analyst()
    agent, _ = build_agent(api, mini_model_dir, llm, sink=DbStepSink(api.state.sessions))
    out = await agent.investigate(alert.alert_id, requested_by="test")
    assert out is not None
    assert out.status == "completed", out.guardrails
    assert out.decision == "block_sender"
    assert out.checker is not None
    assert out.checker["ok"] is True

    # Every node of the graph emitted at least one step, in graph order, numbered without gaps.
    nodes = [s.node for s in out.steps]
    assert set(NODES) <= set(nodes)
    first_seen = list(dict.fromkeys(nodes))
    assert first_seen == list(NODES)
    assert [s.seq for s in out.steps] == list(range(len(out.steps)))
    for s in out.steps:
        validate("agent_step", s.model_dump(mode="json"))
    kinds = {s.kind.value for s in out.steps}
    assert {"thought", "tool_call", "tool_result", "analysis", "decision"} <= kinds
    assert {"approval_request", "report", "final"} <= kinds

    # The steps are persisted (FR-43) exactly once each.
    async with api.state.sessions() as db:
        rows = (
            (
                await db.execute(
                    select(AgentStepRow)
                    .where(AgentStepRow.run_id == out.run_id)
                    .order_by(AgentStepRow.seq)
                )
            )
            .scalars()
            .all()
        )
        assert [r.seq for r in rows] == [s.seq for s in out.steps]

        # A pending approval, target from the evidence packets, nothing written to mav:control.
        approval = (await db.execute(select(Approval))).scalar_one()
        assert approval.status == "pending"
        assert approval.target == ATTACKER
        assert approval.alert_id == alert.alert_id

        run = await db.get(AgentRun, out.run_id)
        assert run is not None
        assert (run.status, run.decision, run.trigger) == ("completed", "block_sender", "manual")
        assert run.llm_calls == len(llm.requests) == 2  # gather + analyze
        assert run.input_tokens == 2000
        assert run.output_tokens == 400
        assert run.cost_usd == 0  # the scripted model is free
        assert run.report_id == out.report_id
        assert run.checker["ok"] is True

        report = await db.get(Report, out.report_id)
        assert report is not None
        assert "## Investigation" in report.body
        assert "- Citation checker: passed (" in report.body
        assert "estimated cost $0.0000" in report.body  # cost per investigation (senior note)

        row = await db.get(AlertRow, alert.alert_id)
        assert row is not None
        assert row.status == "awaiting_approval"  # set by block_sender (Phase 4 tool)

        audit = [
            (a.action, a.actor)
            for a in (await db.execute(select(AuditLog).order_by(AuditLog.id))).scalars()
        ]
    assert ("alert.status", f"agent:{out.run_id}") in audit


async def test_monitor_recommendation_reopens_the_alert_and_requests_nothing(
    api: Api, mini_model_dir: Path, mini_entries: list[tuple[str, MavMessage]]
) -> None:
    from tests.agent.support import good_analysis

    _, alert = await seed_attack(api, mini_entries)
    llm = analyst(lambda req, _k: good_analysis(req, "monitor"))
    agent, _ = build_agent(api, mini_model_dir, llm)
    out = await agent.investigate(alert.alert_id)
    assert out is not None
    assert out.decision == "monitor"
    assert "request_approval" not in {s.node for s in out.steps}
    async with api.state.sessions() as db:
        assert (await db.execute(select(Approval))).first() is None
        row = await db.get(AlertRow, alert.alert_id)
        assert row is not None
        assert row.status == "open"  # back to the analyst queue


async def test_model_requested_tools_are_capped_and_state_changing_tools_refused(
    api: Api, mini_model_dir: Path, mini_entries: list[tuple[str, MavMessage]]
) -> None:
    _, alert = await seed_attack(api, mini_entries)

    def gather(_req, k):  # type: ignore[no-untyped-def]
        if k == 0:
            return reply(
                "Checking more context.",
                calls=[
                    ("get_traffic_stats", {"drone_id": 1, "seconds": 10}),
                    ("block_sender", {"alert_id": str(alert.alert_id), "reason": "now"}),
                    ("get_recent_packets", {"limit": 5000}),  # invalid arguments
                ],
            )
        return reply("More.", calls=[("get_traffic_stats", {"drone_id": 2})] * 5)

    llm = analyst(gather=gather)
    agent, _ = build_agent(api, mini_model_dir, llm)
    out = await agent.investigate(alert.alert_id)
    assert out is not None
    calls = [s for s in out.steps if s.node == "gather_evidence" and s.kind.value == "tool_call"]
    assert len(calls) == 5 + agent.cfg.max_extra_tool_calls  # 5 baseline calls made by code
    guard = [s for s in out.steps if s.kind.value == "guardrail" and "block_sender" in s.summary]
    assert guard, "the model's direct block_sender call is refused with a guardrail step"
    async with api.state.sessions() as db:
        approvals = (await db.execute(select(Approval))).scalars().all()
        run = await db.get(AgentRun, out.run_id)
    # Only the decide node (code) may request a block: at most one approval, from evidence.
    assert len(approvals) <= 1
    assert all(a.target == ATTACKER for a in approvals)
    assert run is not None
    assert run.tool_calls == agent.cfg.max_extra_tool_calls
