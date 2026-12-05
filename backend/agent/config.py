"""Sentinel agent configuration from the environment (``.env.example``, "Sentinel agent").

Secrets are not stored here: the Anthropic SDK reads ``ANTHROPIC_API_KEY`` (or an ``ant auth
login`` profile) itself. The per-run limits in the admin settings (``agent.max_steps``,
``agent.token_budget``) take precedence over ``AGENT_MAX_STEPS`` / ``AGENT_TOKEN_BUDGET``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from os import environ

from agent.flood import FloodPolicy
from app.config import ConfigError

# "reference": the offline rule-based analyst (agent/llm/reference_llm.py; e2e and key-less demos).
PROVIDERS = ("anthropic", "ollama", "reference", "none")
EFFORTS = ("low", "medium", "high", "xhigh", "max")


def _bool(value: str) -> bool:
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class AgentConfig:
    provider: str = "anthropic"
    fallback: str = "ollama"  # second provider tried when the first is unavailable, or "none"
    anthropic_model: str = "claude-opus-5-5"
    anthropic_effort: str = "medium"
    # Server-side refusal fallback (beta): "default" = the API's own fallback model, "off" = none.
    anthropic_server_fallback: str = "default"
    anthropic_max_tokens: int = 16_000
    anthropic_timeout_s: float = 60.0
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1:8b"
    ollama_timeout_s: float = 120.0
    max_steps: int = 12
    token_budget: int = 60_000
    max_extra_tool_calls: int = 4
    concurrency: int = 2
    auto_investigate: bool = True
    chat_history_turns: int = 5
    # How long the trigger waits for the backend consumer to persist a new alert.
    alert_wait_s: float = 10.0
    # A provider that failed is skipped for this long (no repeated timeouts during an outage).
    provider_cooldown_s: float = 60.0
    # Optional JSON price overrides: {"model": [input, output, cache_read, cache_write] per MTok}.
    prices_json: str = ""
    # ADR-0016: only a sustained flood may lead to block_sender (after approval).
    flood: FloodPolicy = field(default_factory=FloodPolicy)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> AgentConfig:
        e = environ if env is None else env

        def get(key: str, default: str) -> str:
            value = e.get(key, "")
            return value.strip() if value.strip() else default

        cfg = cls(
            provider=get("LLM_PROVIDER", "anthropic").lower(),
            fallback=get("LLM_FALLBACK", "ollama").lower(),
            anthropic_model=get("ANTHROPIC_MODEL", "claude-opus-5-5"),
            anthropic_effort=get("ANTHROPIC_EFFORT", "medium").lower(),
            anthropic_server_fallback=get("ANTHROPIC_SERVER_FALLBACK", "default").lower(),
            anthropic_max_tokens=int(get("ANTHROPIC_MAX_TOKENS", "16000")),
            anthropic_timeout_s=float(get("ANTHROPIC_TIMEOUT_S", "60")),
            ollama_url=get("OLLAMA_URL", "http://localhost:11434"),
            ollama_model=get("OLLAMA_MODEL", "llama3.1:8b"),
            ollama_timeout_s=float(get("OLLAMA_TIMEOUT_S", "120")),
            max_steps=int(get("AGENT_MAX_STEPS", "12")),
            token_budget=int(get("AGENT_TOKEN_BUDGET", "60000")),
            max_extra_tool_calls=int(get("AGENT_MAX_EXTRA_TOOL_CALLS", "4")),
            concurrency=int(get("AGENT_CONCURRENCY", "2")),
            auto_investigate=_bool(get("AGENT_AUTO_INVESTIGATE", "true")),
            chat_history_turns=int(get("AGENT_CHAT_HISTORY_TURNS", "5")),
            alert_wait_s=float(get("AGENT_ALERT_WAIT_S", "10")),
            provider_cooldown_s=float(get("LLM_PROVIDER_COOLDOWN_S", "60")),
            prices_json=e.get("LLM_PRICES_JSON", "").strip(),
            flood=FloodPolicy(
                rate_per_s=float(get("AGENT_FLOOD_RATE_PER_S", "20")),
                sustained_s=int(get("AGENT_FLOOD_SUSTAINED_S", "3")),
                hold_s=float(get("AGENT_FLOOD_HOLD_S", "4")),
            ),
        )
        cfg.validate()
        return cfg

    def validate(self) -> None:
        if self.provider not in PROVIDERS:
            raise ConfigError(f"LLM_PROVIDER must be one of {', '.join(PROVIDERS)}")
        if self.fallback not in PROVIDERS:
            raise ConfigError(f"LLM_FALLBACK must be one of {', '.join(PROVIDERS)}")
        if self.anthropic_effort not in EFFORTS:
            raise ConfigError(f"ANTHROPIC_EFFORT must be one of {', '.join(EFFORTS)}")
        if self.anthropic_server_fallback not in ("default", "off"):
            raise ConfigError("ANTHROPIC_SERVER_FALLBACK must be 'default' or 'off'")
        if self.max_steps < 1 or self.token_budget < 1000:
            raise ConfigError("AGENT_MAX_STEPS must be >= 1 and AGENT_TOKEN_BUDGET >= 1000")
        if not 0 <= self.max_extra_tool_calls <= 20:
            raise ConfigError("AGENT_MAX_EXTRA_TOOL_CALLS must be 0..20")
        if not 1 <= self.concurrency <= 16:
            raise ConfigError("AGENT_CONCURRENCY must be 1..16")
        try:
            self.flood.validate()
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc
