"""A deterministic stand-in LLM for tests and the offline eval (no network, no key).

``ScriptedLlm(script)`` answers each request with ``script(req, n)`` (n = call number from 0), or
with the next item of a list. It records every request it receives, so tests can inspect exactly
what would have been sent to a provider (prompt-injection and data-minimisation tests).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Any

from agent.llm.base import LlmRequest, LlmResponse, LlmUnavailable, ToolCall, Usage

Script = Callable[[LlmRequest, int], "LlmResponse | Exception"]


def reply(
    text: str = "",
    *,
    calls: Sequence[tuple[str, dict[str, Any]]] = (),
    usage: Usage | None = None,
    model: str = "scripted-1",
    provider: str = "scripted",
) -> LlmResponse:
    tool_calls = [ToolCall(id=f"call_{i}", name=n, arguments=a) for i, (n, a) in enumerate(calls)]
    return LlmResponse(
        text=text,
        tool_calls=tool_calls,
        usage=usage or Usage(input_tokens=1000, output_tokens=200),
        provider=provider,
        model=model,
        stop_reason="tool_use" if tool_calls else "end_turn",
    )


def json_reply(obj: Any, **kwargs: Any) -> LlmResponse:
    return reply(json.dumps(obj), **kwargs)


class ScriptedLlm:
    def __init__(
        self, script: Script | Sequence[LlmResponse | Exception], name: str = "scripted"
    ) -> None:
        self.name = name
        self.requests: list[LlmRequest] = []
        if callable(script):
            self._script: Script = script
        else:
            items = list(script)

            def from_list(_req: LlmRequest, n: int) -> LlmResponse | Exception:
                if n >= len(items):
                    return LlmUnavailable("script exhausted")
                return items[n]

            self._script = from_list

    async def complete(self, req: LlmRequest) -> LlmResponse:
        n = len(self.requests)
        self.requests.append(req)
        out = self._script(req, n)
        if isinstance(out, Exception):
            raise out
        return out

    def sent_text(self) -> str:
        """Everything Sentinel wrote into the requests (system, user turns, tool results)."""
        from agent.llm.base import ToolResultsTurn, UserTurn

        parts: list[str] = []
        for r in self.requests:
            parts.append(r.system)
            for t in r.turns:
                if isinstance(t, UserTurn):
                    parts.append(t.text)
                elif isinstance(t, ToolResultsTurn):
                    parts += [x.content for x in t.results]
        return "\n".join(parts)


class DownLlm:
    """Always unavailable (an LLM outage)."""

    name = "down"

    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, req: LlmRequest) -> LlmResponse:
        self.calls += 1
        raise LlmUnavailable("down: connection refused")
