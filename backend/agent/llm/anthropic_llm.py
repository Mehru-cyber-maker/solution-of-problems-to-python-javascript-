"""Anthropic Messages API provider (the default; FR-48).

- Official ``anthropic`` SDK, async client; credentials resolved by the SDK
  (``ANTHROPIC_API_KEY`` or an ``ant auth login`` profile), never stored by Sentinel.
- Adaptive thinking is always on for the default model; depth is set with ``output_config.effort``
  (explicit, from ``ANTHROPIC_EFFORT``).
- ``tool_choice`` stays ``auto`` (forced tool use is rejected by current models); tool arguments
  are validated by the strict Pydantic models in :mod:`agent.tools` before any tool runs.
- Structured outputs (``output_config.format``) for the analysis JSON.
- The system prompt and tool list are cached (they never change within a deployment); the growing
  conversation uses automatic caching.
- Server-side refusal fallback (beta, on by default): if the model declines, the API re-runs the
  request on its default fallback model; a refusal that survives it raises :class:`LlmRefused`.
- The assistant's raw content blocks (thinking included) are passed back unchanged.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from agent.config import AgentConfig
from agent.llm.base import (
    AssistantTurn,
    LlmRefused,
    LlmRequest,
    LlmResponse,
    LlmUnavailable,
    ToolCall,
    ToolResultsTurn,
    Turn,
    Usage,
    UserTurn,
)

log = logging.getLogger("backend.agent.llm")

SERVER_FALLBACK_BETA = "server-side-fallback-2026-07-01"


def _assistant_content(response: LlmResponse) -> list[dict[str, Any]]:
    if response.provider == "anthropic" and response.raw is not None:
        return list(response.raw)  # unchanged, thinking blocks included
    # A turn produced by another provider (after a fallback): rebuild it from neutral fields.
    blocks: list[dict[str, Any]] = []
    if response.text:
        blocks.append({"type": "text", "text": response.text})
    blocks += [
        {"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments}
        for c in response.tool_calls
    ]
    return blocks or [{"type": "text", "text": "(no content)"}]


def to_messages(turns: list[Turn]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    for turn in turns:
        if isinstance(turn, UserTurn):
            messages.append({"role": "user", "content": turn.text})
        elif isinstance(turn, AssistantTurn):
            messages.append({"role": "assistant", "content": _assistant_content(turn.response)})
        elif isinstance(turn, ToolResultsTurn):
            # All results of one assistant turn go back in ONE user message.
            messages.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": r.call_id,
                            "content": r.content,
                            "is_error": r.is_error,
                        }
                        for r in turn.results
                    ],
                }
            )
    return messages


class AnthropicLlm:
    name = "anthropic"

    def __init__(self, cfg: AgentConfig, client: Any | None = None) -> None:
        self.cfg = cfg
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            import anthropic

            self._client = anthropic.AsyncAnthropic(
                timeout=self.cfg.anthropic_timeout_s, max_retries=2
            )
        return self._client

    def request_kwargs(self, req: LlmRequest) -> dict[str, Any]:
        output_config: dict[str, Any] = {"effort": self.cfg.anthropic_effort}
        if req.json_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": req.json_schema}
        kwargs: dict[str, Any] = {
            "model": self.cfg.anthropic_model,
            "max_tokens": req.max_tokens,
            "system": [
                {"type": "text", "text": req.system, "cache_control": {"type": "ephemeral"}}
            ],
            "messages": to_messages(req.turns),
            "thinking": {"type": "adaptive"},
            "output_config": output_config,
            "cache_control": {"type": "ephemeral"},
        }
        if req.tools:
            kwargs["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.input_schema}
                for t in req.tools
            ]
            kwargs["tool_choice"] = {"type": "auto"}
        if self.cfg.anthropic_server_fallback == "default":
            kwargs["betas"] = [SERVER_FALLBACK_BETA]
            kwargs["fallbacks"] = "default"
        return kwargs

    async def complete(self, req: LlmRequest) -> LlmResponse:
        import anthropic

        try:
            msg = await self.client.beta.messages.create(**self.request_kwargs(req))
        except anthropic.AnthropicError as exc:
            status = getattr(exc, "status_code", None)
            log.warning(
                "anthropic request failed",
                extra={"error": type(exc).__name__, "status": status, "purpose": req.purpose},
            )
            raise LlmUnavailable(f"anthropic: {type(exc).__name__}") from exc
        if msg.stop_reason == "refusal":
            details = getattr(msg, "stop_details", None)
            category = getattr(details, "category", None) if details else None
            raise LlmRefused(f"anthropic: refused (category {category})")
        text = "".join(b.text for b in msg.content if b.type == "text")
        calls = [
            ToolCall(id=b.id or f"call_{uuid.uuid4().hex[:12]}", name=b.name, arguments=b.input)
            for b in msg.content
            if b.type == "tool_use"
        ]
        u = msg.usage
        usage = Usage(
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_read_tokens=u.cache_read_input_tokens or 0,
            cache_write_tokens=u.cache_creation_input_tokens or 0,
        )
        return LlmResponse(
            text=text,
            tool_calls=calls,
            usage=usage,
            provider=self.name,
            model=str(msg.model),
            stop_reason=str(msg.stop_reason),
            raw=[b.to_dict(mode="json") for b in msg.content],
        )
