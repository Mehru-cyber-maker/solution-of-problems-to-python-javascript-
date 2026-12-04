"""Per-run state shared by the graph nodes: budget, ledger, steps, LLM access.

Budget (FR-46): a *step* is one LLM call or one tool call the model asked for (the baseline evidence
calls made by code are not counted); tokens are input + output + cache tokens as the provider
reports them. Before every LLM call the run checks both limits; the provider's ``max_tokens`` is
capped at what is left. A single call can still overshoot by its input size (input is only known
after the call); the overshoot is reported, and no further call is made.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from agent.checker import Checker, CheckResult
from agent.config import AgentConfig
from agent.ledger import Ledger
from agent.llm.base import (
    LlmClient,
    LlmRefused,
    LlmRequest,
    LlmResponse,
    LlmUnavailable,
    ToolDef,
)
from agent.pricing import RunUsage
from agent.steps import StepEmitter
from agent.store import AgentStore, Limits
from agent.tools import TOOLS, ToolBackend, ToolContext

log = logging.getLogger("backend.agent")

MIN_CALL_TOKENS = 1024  # do not start an LLM call with less output room than this

READ_ONLY_TOOLS = tuple(
    name for name, spec in TOOLS.items() if spec.read_only and name != "generate_report"
)


def tool_defs() -> list[ToolDef]:
    """What the model may call: the read-only tools only (never block_sender/generate_report)."""
    return [
        ToolDef(name=n, description=TOOLS[n].description, input_schema=TOOLS[n].input_schema())
        for n in READ_ONLY_TOOLS
    ]


@dataclass
class Budget:
    limits: Limits
    usage: RunUsage
    steps: int = 0
    tool_calls: int = 0

    @property
    def tokens_used(self) -> int:
        return self.usage.total.total

    def exhausted(self) -> str | None:
        if self.steps >= self.limits.max_steps:
            return f"step budget exhausted ({self.steps} of {self.limits.max_steps} steps)"
        if self.limits.token_budget - self.tokens_used < MIN_CALL_TOKENS:
            return (
                f"token budget exhausted ({self.tokens_used:,} of "
                f"{self.limits.token_budget:,} tokens)"
            )
        return None

    def output_cap(self, cap: int) -> int:
        return max(MIN_CALL_TOKENS, min(cap, self.limits.token_budget - self.tokens_used))


@dataclass
class RunContext:
    run_id: uuid.UUID
    mode: str
    cfg: AgentConfig
    tools: ToolBackend
    store: AgentStore
    llm: LlmClient | None
    steps: StepEmitter
    budget: Budget
    protected: frozenset[tuple[str, int]]
    ledger: Ledger = field(default_factory=Ledger)
    alert: Any = None  # dronenet_common.Alert
    degraded_reason: str | None = None
    analysis: dict[str, Any] | None = None
    analysis_source: str = "llm"
    check: CheckResult | None = None
    revised: bool = False
    decision: Any = None  # agent.decide.Decision
    approval: Any = None  # BlockSenderResult
    report: Any = None  # ReportResult
    set_investigating: bool = False
    errors: list[str] = field(default_factory=list)

    @property
    def tool_ctx(self) -> ToolContext:
        return ToolContext.for_agent(self.run_id)

    @property
    def checker(self) -> Checker:
        return Checker(self.ledger)

    def degrade(self, reason: str) -> None:
        if self.degraded_reason is None:
            self.degraded_reason = reason

    async def call_llm(self, node: str, req: LlmRequest) -> LlmResponse | None:
        """One budgeted LLM call; None (and the run degrades) on outage, refusal or budget."""
        if self.llm is None:
            self.degrade("no LLM provider is configured")
            return None
        reason = self.budget.exhausted()
        if reason is not None:
            self.degrade(reason)
            await self.steps.emit(node, "guardrail", f"Stopped: {reason}.", {"budget": reason})
            return None
        req.max_tokens = self.budget.output_cap(self.cfg.anthropic_max_tokens)
        self.budget.steps += 1
        try:
            resp = await self.llm.complete(req)
        except LlmRefused as exc:
            self.degrade(f"the model declined the request ({exc})")
            await self.steps.emit(node, "error", f"LLM refused: {exc}", {"error": str(exc)})
            return None
        except LlmUnavailable as exc:
            self.degrade(f"the LLM is unavailable ({exc})")
            await self.steps.emit(node, "error", f"LLM unavailable: {exc}", {"error": str(exc)})
            return None
        self.budget.usage.add(resp.provider, resp.model, resp.usage)
        return resp
