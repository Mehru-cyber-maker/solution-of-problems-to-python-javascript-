"""Chat mode (FR-47): an analyst asks, Sentinel answers with read-only tools and citations.

``receive_question → answer → check_answer`` (a fixed LangGraph graph). The answer passes the same
citation checker as investigations, with one revision; remaining problems are appended to the
answer as a visible warning. Chat can never change state: only read-only tools are offered.
"""

from __future__ import annotations

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from agent.context import RunContext, tool_defs
from agent.graph import run_tool
from agent.llm.base import (
    AssistantTurn,
    LlmRequest,
    LlmResponse,
    ToolResult,
    ToolResultsTurn,
    Turn,
    Usage,
    UserTurn,
)
from agent.prompts import CHAT_SYSTEM

REVISE_ANSWER = """\
The automated checker found these problems in your answer:
{problems}
Rewrite the answer. Cite evidence for every fact and remove any number or address that is not in \
the tool results. Do not call more tools."""

UNAVAILABLE = (
    "Sentinel's language model is not available right now ({reason}), so I cannot answer this "
    "question. The dashboard's alerts, traffic statistics and reports are still up to date."
)


class ChatState(TypedDict, total=False):
    ctx: RunContext
    question: str
    history: list[tuple[str, str]]
    turns: list[Turn]
    answer: str


def _history_turns(history: list[tuple[str, str]]) -> list[Turn]:
    turns: list[Turn] = []
    for q, a in history:
        turns.append(UserTurn(q))
        turns.append(
            AssistantTurn(
                LlmResponse(
                    text=a,
                    tool_calls=[],
                    usage=Usage(),
                    provider="history",
                    model="",
                    stop_reason="end_turn",
                )
            )
        )
    return turns


async def receive_question(state: ChatState) -> dict[str, Any]:
    ctx = state["ctx"]
    text = state["question"]
    opening = text
    if ctx.alert is not None:
        src = ctx.ledger.add_alert(ctx.alert)
        opening = (
            f"The analyst is looking at alert {ctx.alert.alert_id}:\n{src.render()}"
            f"\n\nQuestion: {text}"
        )
    await ctx.steps.emit(
        "receive_question",
        "thought",
        f"Question: {text}",
        {
            "history_turns": len(state.get("history") or []),
            "alert_id": str(ctx.alert.alert_id) if ctx.alert else None,
        },
    )
    return {"turns": [*_history_turns(state.get("history") or []), UserTurn(opening)]}


async def answer(state: ChatState) -> dict[str, Any]:
    ctx = state["ctx"]
    turns = list(state["turns"])
    final = ""
    while True:
        resp = await ctx.call_llm(
            "answer", LlmRequest(CHAT_SYSTEM, list(turns), tools=tool_defs(), purpose="chat")
        )
        if resp is None:
            break
        turns.append(AssistantTurn(resp))
        if not resp.tool_calls:
            final = resp.text.strip()
            break
        await ctx.steps.emit(
            "answer",
            "thought",
            resp.text or f"Looking up {len(resp.tool_calls)} thing(s).",
            {"provider": resp.provider, "model": resp.model},
        )
        results = []
        for call in resp.tool_calls:
            if ctx.budget.exhausted():
                results.append(ToolResult(call.id, call.name, "error: step budget exhausted", True))
                continue
            ctx.budget.steps += 1
            ctx.budget.tool_calls += 1
            src, text = await run_tool(ctx, "answer", call.name, call.arguments)
            results.append(ToolResult(call.id, call.name, text, is_error=src is None))
        turns.append(ToolResultsTurn(results))
    if not final:
        final = UNAVAILABLE.format(reason=ctx.degraded_reason or "no answer was produced")
        ctx.degrade(ctx.degraded_reason or "no answer was produced")
    return {"turns": turns, "answer": final}


async def check_answer(state: ChatState) -> dict[str, Any]:
    ctx = state["ctx"]
    text = state["answer"]
    question = state["question"]
    if ctx.degraded_reason is None:
        check = ctx.checker.check_answer(text, question)
        if not check.ok:
            await ctx.steps.emit(
                "check_answer",
                "guardrail",
                f"Citation checker: {len(check.problems)} problem(s); asking for one revision.",
                {"problems": check.problems[:20]},
            )
            turns = [
                *state["turns"],
                UserTurn(
                    REVISE_ANSWER.format(problems="\n".join(f"- {p}" for p in check.problems))
                ),
            ]
            resp = await ctx.call_llm(
                "check_answer",
                LlmRequest(CHAT_SYSTEM, turns, tools=tool_defs(), purpose="revise"),
            )
            if resp is None:
                # The first answer exists: a failed revision call flags it, it does not hide it.
                ctx.degraded_reason = None
            elif resp.text.strip() and not resp.tool_calls:
                ctx.revised = True
                text = resp.text.strip()
            check = ctx.checker.check_answer(text, question)
        ctx.check = check
        if not check.ok:
            text += "\n\n⚠ Not verified by the citation checker: " + "; ".join(check.problems[:5])
    await ctx.steps.emit(
        "check_answer",
        "answer",
        text[:500],
        {
            "answer": text,
            "checker": ctx.check.to_dict() if ctx.check else None,
            "revised": ctx.revised,
        },
    )
    return {"answer": text}


def build_chat_graph() -> Any:
    g = StateGraph(ChatState)
    g.add_node("receive_question", receive_question)
    g.add_node("answer", answer)
    g.add_node("check_answer", check_answer)
    g.add_edge(START, "receive_question")
    g.add_edge("receive_question", "answer")
    g.add_edge("answer", "check_answer")
    g.add_edge("check_answer", END)
    return g.compile()
