"""Token usage and estimated cost per investigation (FR-50).

Prices are USD per million tokens: (input, output, cache read, cache write at the 5-minute TTL),
Anthropic first-party list prices as of 2026-11. They change: override with ``LLM_PRICES_JSON``,
e.g. ``{"claude-opus-5-5": [4, 20, 0.2, 5]}``. Local providers (Ollama) cost nothing; a model
with no known price is reported as "price unknown", never guessed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from agent.llm.base import Usage

PRICES_AS_OF = "2026-11"
DEFAULT_PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-opus-5-5": (4.0, 20.0, 0.20, 5.0),
    "claude-opus-5": (5.0, 25.0, 0.50, 6.25),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10, 2.5),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
}
FREE_PROVIDERS = {"ollama", "scripted", "reference"}


def load_prices(prices_json: str = "") -> dict[str, tuple[float, float, float, float]]:
    prices = dict(DEFAULT_PRICES)
    if prices_json:
        for model, p in json.loads(prices_json).items():
            if len(p) != 4:
                raise ValueError(
                    f"LLM_PRICES_JSON[{model}]: need [input, output, cache_read, cache_write]"
                )
            prices[model] = (float(p[0]), float(p[1]), float(p[2]), float(p[3]))
    return prices


def cost_usd(
    provider: str, model: str, usage: Usage, prices: dict[str, tuple[float, float, float, float]]
) -> float | None:
    if provider in FREE_PROVIDERS:
        return 0.0
    p = prices.get(model)
    if p is None:
        return None
    return (
        usage.input_tokens * p[0]
        + usage.output_tokens * p[1]
        + usage.cache_read_tokens * p[2]
        + usage.cache_write_tokens * p[3]
    ) / 1_000_000


@dataclass
class RunUsage:
    """Tokens and cost of one agent run, per (provider, model)."""

    prices: dict[str, tuple[float, float, float, float]] = field(
        default_factory=lambda: dict(DEFAULT_PRICES)
    )
    by_model: dict[tuple[str, str], Usage] = field(default_factory=dict)
    llm_calls: int = 0

    def add(self, provider: str, model: str, usage: Usage) -> None:
        key = (provider, model)
        self.by_model[key] = self.by_model.get(key, Usage()) + usage
        self.llm_calls += 1

    @property
    def total(self) -> Usage:
        out = Usage()
        for u in self.by_model.values():
            out = out + u
        return out

    @property
    def cost_usd(self) -> float | None:
        """None when any model used has no known price."""
        total = 0.0
        for (provider, model), u in self.by_model.items():
            c = cost_usd(provider, model, u, self.prices)
            if c is None:
                return None
            total += c
        return total

    def models(self) -> list[str]:
        return [f"{p}/{m}" for p, m in self.by_model]

    def to_dict(self) -> dict[str, Any]:
        t = self.total
        return {
            "llm_calls": self.llm_calls,
            "input_tokens": t.input_tokens,
            "output_tokens": t.output_tokens,
            "cache_read_tokens": t.cache_read_tokens,
            "cache_write_tokens": t.cache_write_tokens,
            "cost_usd": None if self.cost_usd is None else round(self.cost_usd, 6),
            "models": self.models(),
            "prices_as_of": PRICES_AS_OF,
        }

    def cost_line(self) -> str:
        t = self.total
        if not self.llm_calls:
            return "LLM usage: none (deterministic report); estimated cost $0.00."
        cost = self.cost_usd
        cost_text = "price unknown" if cost is None else f"${cost:.4f}"
        return (
            f"LLM usage: {self.llm_calls} call(s), {t.input_tokens:,} input + "
            f"{t.output_tokens:,} output tokens ({t.cache_read_tokens:,} cache read, "
            f"{t.cache_write_tokens:,} cache write) on {', '.join(self.models())}; "
            f"estimated cost {cost_text} (list prices as of {PRICES_AS_OF})."
        )
