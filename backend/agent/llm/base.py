"""Provider-neutral LLM interface used by the Sentinel graph (FR-48).

The graph builds an :class:`LlmRequest` from neutral turns (user text, the assistant's previous
response, tool results); each provider converts them to its own wire format. Assistant turns keep
the provider's raw content (Anthropic thinking blocks are passed back unchanged in a tool loop).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class LlmError(Exception):
    """Base class for LLM failures."""


class LlmUnavailable(LlmError):  # noqa: N818 - reads better than LlmUnavailableError
    """The provider could not answer (network, timeout, overload, auth, missing credentials, bad
    response). The caller may try another provider or degrade to the deterministic report."""


class LlmRefused(LlmError):  # noqa: N818
    """The model declined the request (``stop_reason: refusal``) after any server-side fallback."""


@dataclass(frozen=True)
class ToolDef:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def total(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
        )

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
        )


@dataclass(frozen=True)
class LlmResponse:
    text: str
    tool_calls: list[ToolCall]
    usage: Usage
    provider: str
    model: str  # the model that actually answered (a server-side fallback may differ)
    stop_reason: str
    raw: Any = None  # provider-native assistant content, passed back unchanged


# ── conversation turns ──────────────────────────────────────────────────────────
@dataclass(frozen=True)
class UserTurn:
    text: str


@dataclass(frozen=True)
class AssistantTurn:
    response: LlmResponse


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    name: str
    content: str
    is_error: bool = False


@dataclass(frozen=True)
class ToolResultsTurn:
    results: list[ToolResult]


Turn = UserTurn | AssistantTurn | ToolResultsTurn


@dataclass
class LlmRequest:
    system: str
    turns: list[Turn]
    tools: list[ToolDef] = field(default_factory=list)
    json_schema: dict[str, Any] | None = None  # structured output (the final text is JSON)
    max_tokens: int = 16_000
    purpose: str = ""  # for logs and tests: "gather", "analyze", "revise", "chat"


class LlmClient(Protocol):
    name: str

    async def complete(self, req: LlmRequest) -> LlmResponse: ...
