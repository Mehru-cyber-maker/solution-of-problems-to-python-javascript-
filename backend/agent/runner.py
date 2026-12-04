"""Runs the Sentinel graphs: one investigation per alert, one chat turn per question.

:class:`SentinelAgent` owns the run lifecycle around the graphs: the ``agent_runs`` row, the
limits (admin settings over environment), the step emitter, and the guarantees that hold even when
something fails — every run ends with a ``final`` step, an investigation always ends with a report
(deterministic if need be, FR-46), and the run row records tokens, cost and the outcome.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from agent.chat import build_chat_graph
from agent.config import AgentConfig
from agent.context import Budget, RunContext
from agent.fallback import deterministic_analysis
from agent.graph import build_investigation_graph, write_report
from agent.ledger import ALERT_REF
from agent.llm.base import LlmClient
from agent.llm.guard import Scrubber
from agent.pricing import RunUsage, load_prices
from agent.prompts import PROMPT_VERSION
from agent.steps import StepEmitter, StepSink
from agent.store import AgentStore, RunRecord
from agent.tools import ToolBackend
from dronenet_common import AgentStep

log = logging.getLogger("backend.agent")


class AlertNotFound(LookupError):  # noqa: N818
    pass


@dataclass
class RunOutcome:
    run_id: uuid.UUID
    status: str
    decision: str | None
    report_id: uuid.UUID | None
    degraded_reason: str | None
    duration_s: float
    usage: dict[str, Any]
    checker: dict[str, Any] | None
    approval: Any = None
    steps: list[AgentStep] = field(default_factory=list)
    analysis: dict[str, Any] | None = None
    guardrails: list[str] = field(default_factory=list)


@dataclass
class ChatOutcome:
    run_id: uuid.UUID
    conversation_id: uuid.UUID
    answer: str
    status: str
    degraded_reason: str | None
    duration_s: float
    usage: dict[str, Any]
    checker: dict[str, Any] | None
    steps: list[AgentStep] = field(default_factory=list)


class SentinelAgent:
    def __init__(
        self,
        *,
        cfg: AgentConfig,
        tools: ToolBackend,
        store: AgentStore,
        llm: LlmClient | None,
        sink: StepSink,
        protected: Callable[[], frozenset[tuple[str, int]]],
        clock: Callable[[], float] = time.time,
        scrubber: Scrubber | None = None,
        metrics: Any | None = None,
    ) -> None:
        self.cfg = cfg
        self.tools = tools
        self.store = store
        self.llm = llm
        self.sink = sink
        self.protected = protected
        self.clock = clock
        self.scrubber = scrubber or Scrubber.from_env()
        self.metrics = metrics
        self.prices = load_prices(cfg.prices_json)
        self._investigation = build_investigation_graph()
        self._chat = build_chat_graph()

    async def _context(self, run_id: uuid.UUID, mode: str) -> RunContext:
        limits = await self.store.limits(self.cfg.max_steps, self.cfg.token_budget)
        return RunContext(
            run_id=run_id,
            mode=mode,
            cfg=self.cfg,
            tools=self.tools,
            store=self.store,
            llm=self.llm,
            steps=StepEmitter(run_id, mode, self.sink, clock=self.clock, scrubber=self.scrubber),
            budget=Budget(limits=limits, usage=RunUsage(prices=self.prices)),
            protected=self.protected(),
        )

    def _run_fields(self, ctx: RunContext, status: str) -> dict[str, Any]:
        usage = ctx.budget.usage
        total = usage.total
        models = list(usage.by_model)
        provider, model = models[-1] if models else (None, None)
        return {
            "status": status,
            "provider": provider,
            "model": model,
            "llm_calls": usage.llm_calls,
            "tool_calls": ctx.budget.tool_calls,
            "input_tokens": total.input_tokens,
            "output_tokens": total.output_tokens,
            "cache_read_tokens": total.cache_read_tokens,
            "cache_write_tokens": total.cache_write_tokens,
            "cost_usd": usage.cost_usd,
            "degraded_reason": ctx.degraded_reason,
            "checker": {**ctx.check.to_dict(), "revised": ctx.revised} if ctx.check else {},
        }

    def _observe(self, ctx: RunContext, status: str, decision: str | None, duration: float) -> None:
        if self.metrics is None:
            return
        self.metrics.agent_runs.labels(ctx.mode, status, decision or "none").inc()
        self.metrics.agent_run_seconds.labels(ctx.mode).observe(duration)
        t = ctx.budget.usage.total
        for kind, n in (
            ("input", t.input_tokens),
            ("output", t.output_tokens),
            ("cache_read", t.cache_read_tokens),
            ("cache_write", t.cache_write_tokens),
        ):
            if n:
                self.metrics.agent_tokens.labels(kind).inc(n)
        if ctx.check is not None and not ctx.check.ok:
            self.metrics.agent_checker_problems.labels(ctx.mode).inc(len(ctx.check.problems))

    # ── investigation ───────────────────────────────────────────────────────────
    async def investigate(
        self,
        alert_id: uuid.UUID,
        *,
        trigger: str = "manual",
        requested_by: str = "system",
        run_id: uuid.UUID | None = None,
        run_exists: bool = False,
    ) -> RunOutcome | None:
        """Run the investigation graph. None if an automatic run for the alert already exists."""
        run_id = run_id or uuid.uuid4()
        alert = await self.store.get_alert(alert_id)
        if alert is None:
            raise AlertNotFound(f"alert {alert_id} not found")
        if not run_exists:
            created = await self.store.create_run(
                RunRecord(
                    run_id=run_id,
                    mode="investigation",
                    trigger=trigger,
                    requested_by=requested_by,
                    prompt_version=PROMPT_VERSION,
                    alert_id=alert_id,
                )
            )
            if not created:
                return None
        t0 = time.perf_counter()
        ctx = await self._context(run_id, "investigation")
        ctx.alert = alert
        status = "completed"
        try:
            await self._investigation.ainvoke({"ctx": ctx})
            if ctx.degraded_reason is not None:
                status = "degraded"
        except Exception as exc:  # the run must still end with a report and a final step
            status = "failed"
            ctx.errors.append(f"{type(exc).__name__}: {exc}")
            log.exception("investigation failed", extra={"run_id": str(run_id)})
            await ctx.steps.emit(
                "write_report",
                "error",
                f"Investigation error: {type(exc).__name__}",
                {"error": str(exc)[:500]},
            )
            await self._salvage_report(ctx)
        decision = ctx.decision.action if ctx.decision else "monitor"
        duration = time.perf_counter() - t0
        report_id = ctx.report.report.id if ctx.report else None
        await ctx.steps.emit(
            "write_report",
            "final",
            f"Done: {decision} ({status}) in {duration:.1f} s. {ctx.budget.usage.cost_line()}",
            {
                "status": status,
                "decision": decision,
                "report_id": str(report_id) if report_id else None,
                "degraded_reason": ctx.degraded_reason,
                "duration_s": round(duration, 3),
                "usage": ctx.budget.usage.to_dict(),
            },
        )
        await self.store.finish_run(
            run_id, decision=decision, report_id=report_id, **self._run_fields(ctx, status)
        )
        self._observe(ctx, status, decision, duration)
        log.info(
            "investigation finished",
            extra={
                "run_id": str(run_id),
                "alert_id": str(alert_id),
                "status": status,
                "decision": decision,
                "latency_ms": round(duration * 1000, 1),
            },
        )
        return RunOutcome(
            run_id=run_id,
            status=status,
            decision=decision,
            report_id=report_id,
            degraded_reason=ctx.degraded_reason,
            duration_s=duration,
            usage=ctx.budget.usage.to_dict(),
            checker=ctx.check.to_dict() if ctx.check else None,
            approval=ctx.approval,
            steps=list(ctx.steps.emitted),
            analysis=ctx.analysis,
            guardrails=list(ctx.decision.guardrails) if ctx.decision else [],
        )

    async def _salvage_report(self, ctx: RunContext) -> None:
        """After an unexpected error: a deterministic report recommending monitor."""
        if ctx.report is not None:
            return
        try:
            from agent.decide import Decision

            ctx.degrade(ctx.errors[-1] if ctx.errors else "internal error")
            if ALERT_REF not in ctx.ledger.sources:
                ctx.ledger.add_alert(ctx.alert)
            ctx.analysis = deterministic_analysis(
                ctx.ledger, ctx.degraded_reason or "internal error"
            )
            ctx.analysis_source = "deterministic"
            ctx.check = ctx.checker.check_analysis(ctx.analysis)
            if (
                ctx.decision is None
                or ctx.decision.action != "block_sender"
                or ctx.approval is None
            ):
                ctx.decision = Decision(
                    action="monitor",
                    model_recommendation=None,
                    guardrails=[f"Internal error ({ctx.degraded_reason}): monitor."],
                )
            await write_report({"ctx": ctx})
        except Exception:
            log.exception("could not write the fallback report", extra={"run_id": str(ctx.run_id)})

    # ── chat ────────────────────────────────────────────────────────────────────
    async def chat(
        self,
        question: str,
        *,
        requested_by: str,
        conversation_id: uuid.UUID | None = None,
        alert_id: uuid.UUID | None = None,
    ) -> ChatOutcome:
        run_id = uuid.uuid4()
        conversation_id = conversation_id or run_id
        alert = None
        if alert_id is not None:
            alert = await self.store.get_alert(alert_id)
            if alert is None:
                raise AlertNotFound(f"alert {alert_id} not found")
        history = await self.store.chat_history(conversation_id, self.cfg.chat_history_turns)
        await self.store.create_run(
            RunRecord(
                run_id=run_id,
                mode="chat",
                trigger="chat",
                requested_by=requested_by,
                prompt_version=PROMPT_VERSION,
                alert_id=alert_id,
                conversation_id=conversation_id,
                question=question,
            )
        )
        t0 = time.perf_counter()
        ctx = await self._context(run_id, "chat")
        ctx.alert = alert
        status = "completed"
        answer = ""
        try:
            out = await self._chat.ainvoke({"ctx": ctx, "question": question, "history": history})
            answer = str(out.get("answer") or "")
            if ctx.degraded_reason is not None:
                status = "degraded"
        except Exception as exc:
            status = "failed"
            ctx.degrade(f"{type(exc).__name__}")
            log.exception("chat failed", extra={"run_id": str(run_id)})
            answer = "Sentinel could not answer because of an internal error; please try again."
            await ctx.steps.emit(
                "answer", "error", f"Chat error: {type(exc).__name__}", {"error": str(exc)[:500]}
            )
        duration = time.perf_counter() - t0
        await ctx.steps.emit(
            "check_answer",
            "final",
            f"Answered ({status}) in {duration:.1f} s. {ctx.budget.usage.cost_line()}",
            {
                "status": status,
                "duration_s": round(duration, 3),
                "usage": ctx.budget.usage.to_dict(),
            },
        )
        await self.store.finish_run(run_id, answer=answer, **self._run_fields(ctx, status))
        self._observe(ctx, status, None, duration)
        return ChatOutcome(
            run_id=run_id,
            conversation_id=conversation_id,
            answer=answer,
            status=status,
            degraded_reason=ctx.degraded_reason,
            duration_s=duration,
            usage=ctx.budget.usage.to_dict(),
            checker=ctx.check.to_dict() if ctx.check else None,
            steps=list(ctx.steps.emitted),
        )
