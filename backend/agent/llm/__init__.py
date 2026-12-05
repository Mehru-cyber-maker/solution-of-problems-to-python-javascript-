"""LLM providers behind one interface (FR-48): Anthropic (default), Ollama (offline fallback), and
the rule-based reference analyst (``reference``: offline e2e runs and key-less demos)."""

from __future__ import annotations

from collections.abc import Mapping

from agent.config import AgentConfig
from agent.llm.base import (
    AssistantTurn,
    LlmClient,
    LlmError,
    LlmRefused,
    LlmRequest,
    LlmResponse,
    LlmUnavailable,
    ToolCall,
    ToolDef,
    ToolResult,
    ToolResultsTurn,
    Turn,
    Usage,
    UserTurn,
)
from agent.llm.guard import FallbackLlm, GuardedLlm, Scrubber


def _provider(name: str, cfg: AgentConfig) -> LlmClient | None:
    if name == "anthropic":
        from agent.llm.anthropic_llm import AnthropicLlm

        return AnthropicLlm(cfg)
    if name == "ollama":
        from agent.llm.ollama_llm import OllamaLlm

        return OllamaLlm(cfg)
    if name == "reference":
        from agent.llm.reference_llm import ReferenceLlm

        return ReferenceLlm()
    return None


def build_llm(cfg: AgentConfig, env: Mapping[str, str] | None = None) -> LlmClient | None:
    """The configured provider chain, wrapped in the scrubber; None = deterministic reports only."""
    chain = [
        p for p in (_provider(cfg.provider, cfg), _provider(cfg.fallback, cfg)) if p is not None
    ]
    if cfg.fallback == cfg.provider:
        chain = chain[:1]
    if not chain:
        return None
    return GuardedLlm(
        FallbackLlm(chain, cooldown_s=cfg.provider_cooldown_s), Scrubber.from_env(env)
    )


__all__ = [
    "AssistantTurn",
    "FallbackLlm",
    "GuardedLlm",
    "LlmClient",
    "LlmError",
    "LlmRefused",
    "LlmRequest",
    "LlmResponse",
    "LlmUnavailable",
    "Scrubber",
    "ToolCall",
    "ToolDef",
    "ToolResult",
    "ToolResultsTurn",
    "Turn",
    "Usage",
    "UserTurn",
    "build_llm",
]
