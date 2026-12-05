"""The investigation graph (FR-41): a fixed LangGraph ``StateGraph``.

``receive_alert → gather_evidence → analyze → decide → request_approval? → write_report``

A fixed graph is bounded, auditable and testable: the model never chooses the next node. It
recommends; code gathers the baseline evidence, checks citations, applies the guardrails, creates
the (pending) approval and writes the report. Every node emits steps (FR-43).
"""

from __future__ import annotations

import json
import re
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from agent.context import READ_ONLY_TOOLS, RunContext, tool_defs
from agent.decide import decide
from agent.fallback import deterministic_analysis
from agent.flood import sustained_flooders
from agent.ledger import Source
from agent.llm.base import (
    AssistantTurn,
    LlmRequest,
    ToolResult,
    ToolResultsTurn,
    Turn,
    UserTurn,
)
from agent.prompts import (
    ANALYSIS_SCHEMA,
    ANALYZE_INSTRUCTIONS,
    GATHER_INSTRUCTIONS,
    INVESTIGATION_SYSTEM,
    PROMPT_VERSION,
    REVISE_INSTRUCTIONS,
)
from agent.tools import ToolError, call_tool
from agent.tools.schemas import (
    BlockSenderArgs,
    GenerateReportArgs,
    GetRecentPacketsArgs,
    InvestigationNotes,
    RunAnomalyModelArgs,
    SearchIncidentsArgs,
    TrafficStatsArgs,
)

CONTEXT_PACKETS_S = 5.0
STATS_WINDOW_S = 60.0
FENCE_RE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$")


class State(TypedDict, total=False):
    ctx: RunContext
    decision: str


# ── tool calls (steps + ledger) ─────────────────────────────────────────────────
def _result_summary(src: Source) -> str:
    d = src.data if isinstance(src.data, dict) else {}
    if src.tool == "get_recent_packets":
        return f"{src.ref}: {d.get('count', 0)} message(s)"
    if src.tool == "get_traffic_stats":
        return (
            f"{src.ref}: {d.get('total_messages', 0)} messages, "
            f"{len(d.get('endpoints') or [])} sender endpoint(s)"
        )
    if src.tool == "run_anomaly_model":
        return f"{src.ref}: decision {d.get('decision') or 'none'}, score {d.get('score')}"
    if src.tool == "search_similar_incidents":
        return f"{src.ref}: {len(d.get('matches') or [])} similar incident(s)"
    return src.ref


async def run_tool(
    ctx: RunContext, node: str, name: str, args: dict[str, Any] | BaseModel
) -> tuple[Source | None, str]:
    """Call a read-only tool, record it in the ledger and as steps. Returns (source, text for the
    model): the evidence block, or the error message."""
    shown = args.model_dump(mode="json", exclude_none=True) if isinstance(args, BaseModel) else args
    await ctx.steps.emit(
        node,
        "tool_call",
        f"{name}({', '.join(f'{k}={v}' for k, v in shown.items() if k != 'msg_ids')})",
        {"tool": name, "args": shown},
    )
    if name not in READ_ONLY_TOOLS:
        msg = f"tool {name!r} is not available to the agent (read-only tools only)"
        await ctx.steps.emit(node, "guardrail", msg, {"tool": name})
        return None, msg
    try:
        result = await call_tool(ctx.tools, name, args, ctx.tool_ctx)
    except ToolError as exc:
        await ctx.steps.emit(node, "tool_result", f"{name} failed: {exc}", {"error": str(exc)})
        return None, f"error: {exc}"
    src = ctx.ledger.add(name, shown, result)
    await ctx.steps.emit(
        node,
        "tool_result",
        _result_summary(src),
        {"ref": src.ref, "tool": name, "messages": src.msg_ids[:100]},
    )
    return src, src.render()


def _intro(ctx: RunContext) -> str:
    a = ctx.alert
    return (
        f"Alert {a.alert_id}: {a.attack_type.value} on drone {a.drone_id}, score {a.score}. "
        "The alert and the evidence collected so far follow.\n\n"
    )


# ── nodes ───────────────────────────────────────────────────────────────────────
async def receive_alert(state: State) -> dict[str, Any]:
    ctx = state["ctx"]
    a = ctx.alert
    ctx.ledger.add_alert(a)
    if a.status.value == "open":
        ctx.set_investigating = await ctx.store.set_alert_status(
            a.alert_id,
            expect="open",
            to="investigating",
            actor=ctx.tool_ctx.actor,
            reason="Sentinel investigation started",
        )
    await ctx.steps.emit(
        "receive_alert",
        "thought",
        f"Investigating {a.attack_type.value} alert on drone {a.drone_id} (score {a.score:.3f}).",
        {
            "alert_id": str(a.alert_id),
            "attack_type": a.attack_type.value,
            "score": a.score,
            "evidence": len(a.evidence_msg_ids),
            "prompt_version": PROMPT_VERSION,
        },
    )
    return {}


async def gather_evidence(state: State) -> dict[str, Any]:
    ctx = state["ctx"]
    a = ctx.alert
    node = "gather_evidence"
    baseline: list[tuple[str, BaseModel]] = []
    if a.evidence_msg_ids:
        baseline.append(
            (
                "get_recent_packets",
                GetRecentPacketsArgs(msg_ids=a.evidence_msg_ids[:100], limit=100),
            )
        )
    baseline += [
        (
            "get_recent_packets",
            GetRecentPacketsArgs(
                drone_id=a.drone_id, seconds=CONTEXT_PACKETS_S, until=a.ts, limit=30
            ),
        ),
        (
            "get_traffic_stats",
            TrafficStatsArgs(
                drone_id=a.drone_id,
                seconds=STATS_WINDOW_S,
                # a held flooding alert (ADR-0016): include the traffic since the alert
                until=ctx.cfg.flood.stats_until(a.attack_type.value, a.ts),
            ),
        ),
        ("run_anomaly_model", RunAnomalyModelArgs(alert_id=a.alert_id)),
        ("search_similar_incidents", SearchIncidentsArgs(alert_id=a.alert_id, k=3)),
    ]
    for name, args in baseline:
        await run_tool(ctx, node, name, args)

    n = ctx.cfg.max_extra_tool_calls
    if n == 0 or ctx.llm is None:
        return {}
    turns: list[Turn] = [
        UserTurn(_intro(ctx) + ctx.ledger.render() + "\n\n" + GATHER_INSTRUCTIONS.format(n=n))
    ]
    extra = 0
    while extra < n:
        resp = await ctx.call_llm(
            node,
            LlmRequest(INVESTIGATION_SYSTEM, list(turns), tools=tool_defs(), purpose="gather"),
        )
        if resp is None:
            break
        await ctx.steps.emit(
            node,
            "thought",
            resp.text or f"Requesting {len(resp.tool_calls)} more tool call(s).",
            {"provider": resp.provider, "model": resp.model, "tool_calls": len(resp.tool_calls)},
        )
        turns.append(AssistantTurn(resp))
        if not resp.tool_calls:
            break
        results = []
        for call in resp.tool_calls:
            if extra >= n or ctx.budget.exhausted():
                results.append(
                    ToolResult(call.id, call.name, "error: tool-call budget exhausted", True)
                )
                continue
            extra += 1
            ctx.budget.steps += 1
            ctx.budget.tool_calls += 1
            src, text = await run_tool(ctx, node, call.name, call.arguments)
            results.append(ToolResult(call.id, call.name, text, is_error=src is None))
        turns.append(ToolResultsTurn(results))
    return {}


def _parse(text: str) -> dict[str, Any] | None:
    try:
        obj = json.loads(FENCE_RE.sub("", text))
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None
    if obj.get("recommendation") not in ("block_sender", "monitor", "dismiss"):
        return None
    if not isinstance(obj.get("findings"), list):
        return None
    obj.setdefault("summary", "")
    obj.setdefault("rationale", "")
    obj.setdefault("confidence", "low")
    return obj


async def analyze(state: State) -> dict[str, Any]:
    ctx = state["ctx"]
    node = "analyze"
    analysis: dict[str, Any] | None = None
    if ctx.degraded_reason is None:
        turns: list[Turn] = [
            UserTurn(
                _intro(ctx)
                + ctx.ledger.render()
                + "\n\n"
                + ANALYZE_INSTRUCTIONS.format(alert_id=ctx.alert.alert_id)
            )
        ]
        req = LlmRequest(
            INVESTIGATION_SYSTEM, turns, json_schema=ANALYSIS_SCHEMA, purpose="analyze"
        )
        resp = await ctx.call_llm(node, req)
        if resp is not None:
            analysis = _parse(resp.text)
            check = ctx.checker.check_analysis(analysis) if analysis else None
            problems = check.problems if check else ["the reply was not the requested JSON object"]
            if problems:
                await ctx.steps.emit(
                    node,
                    "guardrail",
                    f"Citation checker: {len(problems)} problem(s); asking for one revision.",
                    {"problems": problems[:20]},
                )
                turns = [
                    *turns,
                    AssistantTurn(resp),
                    UserTurn(
                        REVISE_INSTRUCTIONS.format(problems="\n".join(f"- {p}" for p in problems))
                    ),
                ]
                revised = await ctx.call_llm(
                    node,
                    LlmRequest(
                        INVESTIGATION_SYSTEM, turns, json_schema=ANALYSIS_SCHEMA, purpose="revise"
                    ),
                )
                if revised is not None:
                    ctx.revised = True
                    analysis = _parse(revised.text) or analysis
            if analysis is None and ctx.degraded_reason is None:
                ctx.degrade("the model did not return a valid analysis")
    if analysis is None:
        analysis = deterministic_analysis(ctx.ledger, ctx.degraded_reason or "no LLM")
        ctx.analysis_source = "deterministic"
    ctx.analysis = analysis
    ctx.check = ctx.checker.check_analysis(analysis)
    if not ctx.check.ok:
        await ctx.steps.emit(
            node,
            "guardrail",
            f"Citation checker: {len(ctx.check.problems)} unresolved problem(s), "
            "flagged in the report.",
            {"problems": ctx.check.problems[:20]},
        )
    await ctx.steps.emit(
        node,
        "analysis",
        str(analysis.get("summary") or "Analysis ready."),
        {
            "analysis": analysis,
            "source": ctx.analysis_source,
            "checker": ctx.check.to_dict(),
            "revised": ctx.revised,
        },
    )
    return {}


async def decide_node(state: State) -> dict[str, Any]:
    ctx = state["ctx"]
    a = ctx.alert
    evidence_src = next(
        (
            s
            for s in ctx.ledger.sources.values()
            if s.tool == "get_recent_packets" and "msg_ids" in s.args
        ),
        None,
    )
    evidence = list(evidence_src.data.get("messages", [])) if evidence_src else []
    anomaly = next((s for s in ctx.ledger.sources.values() if s.tool == "run_anomaly_model"), None)
    threshold = None
    if anomaly is not None and isinstance(anomaly.data, dict):
        # The threshold the alert's own detector had to reach (ADR-0008): the Isolation Forest's
        # for an iforest alert, else the admin's threshold for the alert's attack type, else the
        # global classifier threshold. Rule alerts score 1.0 and pass any of them.
        th = anomaly.data.get("thresholds") or {}
        per_type = anomaly.data.get("attack_thresholds") or {}
        if a.model_version.startswith("iforest-"):
            threshold = th.get("iforest")
        else:
            threshold = per_type.get(a.attack_type.value, th.get("xgb"))
    stats = next(
        (
            s
            for s in ctx.ledger.sources.values()
            if s.tool == "get_traffic_stats" and isinstance(s.data, dict) and "error" not in s.data
        ),
        None,
    )
    flooders = (
        sustained_flooders(stats.data.get("endpoints") or [], ctx.cfg.flood) if stats else None
    )
    analysis = ctx.analysis or {}
    d = decide(
        attack_type=a.attack_type.value,
        score=a.score,
        recommendation=(
            None if ctx.analysis_source == "deterministic" else analysis.get("recommendation")
        ),
        checker_ok=bool(ctx.check and ctx.check.ok),
        evidence=evidence,
        protected=ctx.protected,
        threshold=threshold,
        degraded_reason=ctx.degraded_reason,
        sustained_flooders=flooders,
    )
    ctx.decision = d
    for g in d.guardrails:
        await ctx.steps.emit("decide", "guardrail", g, {"guardrail": g})
    await ctx.steps.emit("decide", "decision", f"Decision: {d.action}", d.to_dict())
    return {"decision": d.action}


async def request_approval(state: State) -> dict[str, Any]:
    ctx = state["ctx"]
    rationale = str((ctx.analysis or {}).get("rationale") or "")[:900]
    args = BlockSenderArgs(
        alert_id=ctx.alert.alert_id, reason=f"Sentinel: {rationale or 'see report'}"
    )
    await ctx.steps.emit(
        "request_approval",
        "tool_call",
        f"block_sender(alert_id={ctx.alert.alert_id})",
        {"tool": "block_sender", "args": {"alert_id": str(ctx.alert.alert_id)}},
    )
    try:
        result = await call_tool(ctx.tools, "block_sender", args, ctx.tool_ctx)
    except ToolError as exc:
        ctx.decision.guardrails.append(f"block_sender failed ({exc}); monitor instead.")
        ctx.decision.action = "monitor"
        await ctx.steps.emit(
            "request_approval", "error", f"block_sender failed: {exc}", {"error": str(exc)}
        )
        return {"decision": "monitor"}
    ctx.approval = result
    if result.outcome == "refused":
        ctx.decision.guardrails.append(f"block_sender refused: {result.detail}; monitor instead.")
        ctx.decision.action = "monitor"
        await ctx.steps.emit(
            "request_approval",
            "guardrail",
            f"block_sender refused: {result.detail}",
            result.model_dump(mode="json"),
        )
        return {"decision": "monitor"}
    t = result.target
    await ctx.steps.emit(
        "request_approval",
        "approval_request",
        (
            f"Approval {result.outcome}: block {t.src_ip}:{t.src_port} sys_id {t.sys_id} "
            "(an admin must approve; target taken from the evidence packets)."
            if t
            else result.detail
        ),
        result.model_dump(mode="json"),
    )
    return {}


def analysis_markdown(analysis: dict[str, Any]) -> str:
    lines = [str(analysis.get("summary", "")).strip(), ""]
    findings = analysis.get("findings") or []
    if findings:
        lines.append("Findings:")
        for f in findings:
            cites = ", ".join(str(c) for c in f.get("citations") or [])
            lines.append(f"- {str(f.get('claim', '')).strip()} [{cites}]")
        lines.append("")
    lines.append(
        f"Recommendation: {analysis.get('recommendation')} "
        f"(confidence {analysis.get('confidence')})."
    )
    if analysis.get("rationale"):
        lines += ["", f"Rationale: {str(analysis['rationale']).strip()}"]
    return "\n".join(lines)


async def write_report(state: State) -> dict[str, Any]:
    ctx = state["ctx"]
    a = ctx.alert
    d = ctx.decision
    check = ctx.check
    notes = InvestigationNotes(
        run_id=ctx.run_id,
        prompt_version=PROMPT_VERSION,
        analysis_source=ctx.analysis_source,  # type: ignore[arg-type]
        degraded_reason=ctx.degraded_reason,
        model_recommendation=d.model_recommendation if d else None,
        checker_ok=bool(check and check.ok),
        checker_problems=list(check.problems) if check else [],
        citations_checked=check.citations if check else 0,
        numbers_checked=check.numbers if check else 0,
        revised=ctx.revised,
        guardrails=list(d.guardrails) if d else [],
        cost_line=ctx.budget.usage.cost_line(),
        usage=ctx.budget.usage.to_dict(),
    )
    args = GenerateReportArgs(
        alert_id=a.alert_id,
        decision=d.action if d else "monitor",
        analysis=analysis_markdown(ctx.analysis or {})[:20_000],
        investigation=notes,
    )
    ctx.report = await call_tool(ctx.tools, "generate_report", args, ctx.tool_ctx)
    if ctx.set_investigating and (d is None or d.action != "block_sender"):
        await ctx.store.set_alert_status(
            a.alert_id,
            expect="investigating",
            to="open",
            actor=ctx.tool_ctx.actor,
            reason=f"Sentinel recommends {d.action if d else 'monitor'}; analyst to review",
        )
    report = ctx.report.report
    await ctx.steps.emit(
        "write_report",
        "report",
        report.title,
        {"report_id": str(report.id), "decision": args.decision},
    )
    return {}


def _after_decide(state: State) -> str:
    return "request_approval" if state.get("decision") == "block_sender" else "write_report"


def build_investigation_graph() -> Any:
    g = StateGraph(State)
    g.add_node("receive_alert", receive_alert)
    g.add_node("gather_evidence", gather_evidence)
    g.add_node("analyze", analyze)
    g.add_node("decide", decide_node)
    g.add_node("request_approval", request_approval)
    g.add_node("write_report", write_report)
    g.add_edge(START, "receive_alert")
    g.add_edge("receive_alert", "gather_evidence")
    g.add_edge("gather_evidence", "analyze")
    g.add_edge("analyze", "decide")
    g.add_conditional_edges(
        "decide",
        _after_decide,
        {"request_approval": "request_approval", "write_report": "write_report"},
    )
    g.add_edge("request_approval", "write_report")
    g.add_edge("write_report", END)
    return g.compile()


NODES = (
    "receive_alert",
    "gather_evidence",
    "analyze",
    "decide",
    "request_approval",
    "write_report",
)
