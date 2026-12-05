"""Ollama provider (offline fallback; FR-48): ``POST /api/chat`` over plain HTTP, non-streaming.

Tools use Ollama's function format; structured output uses ``format: <JSON schema>``. Token
counts come from ``prompt_eval_count`` / ``eval_count``; local inference costs nothing.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

import httpx

from agent.config import AgentConfig
from agent.llm.base import (
    AssistantTurn,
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


def to_messages(system: str, turns: list[Turn]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for turn in turns:
        if isinstance(turn, UserTurn):
            messages.append({"role": "user", "content": turn.text})
        elif isinstance(turn, AssistantTurn):
            r = turn.response
            msg: dict[str, Any] = {"role": "assistant", "content": r.text}
            if r.tool_calls:
                msg["tool_calls"] = [
                    {"function": {"name": c.name, "arguments": c.arguments}} for c in r.tool_calls
                ]
            messages.append(msg)
        elif isinstance(turn, ToolResultsTurn):
            messages += [
                {"role": "tool", "tool_name": t.name, "content": t.content} for t in turn.results
            ]
    return messages


class OllamaLlm:
    name = "ollama"

    def __init__(self, cfg: AgentConfig, client: httpx.AsyncClient | None = None) -> None:
        self.cfg = cfg
        self._client = client

    def payload(self, req: LlmRequest) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.cfg.ollama_model,
            "messages": to_messages(req.system, req.turns),
            "stream": False,
            "options": {"temperature": 0, "num_predict": req.max_tokens},
        }
        if req.tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.input_schema,
                    },
                }
                for t in req.tools
            ]
        if req.json_schema is not None:
            body["format"] = req.json_schema
        return body

    async def complete(self, req: LlmRequest) -> LlmResponse:
        url = self.cfg.ollama_url.rstrip("/") + "/api/chat"
        timeout = httpx.Timeout(self.cfg.ollama_timeout_s, connect=2.0)
        try:
            if self._client is not None:
                resp = await self._client.post(url, json=self.payload(req), timeout=timeout)
            else:
                async with httpx.AsyncClient() as client:
                    resp = await client.post(url, json=self.payload(req), timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
        except (httpx.HTTPError, json.JSONDecodeError) as exc:
            log.warning("ollama request failed", extra={"error": type(exc).__name__})
            raise LlmUnavailable(f"ollama: {type(exc).__name__}") from exc
        message = data.get("message") or {}
        calls = []
        for c in message.get("tool_calls") or []:
            fn = c.get("function") or {}
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {"_unparsed": args}
            calls.append(
                ToolCall(
                    id=f"call_{uuid.uuid4().hex[:12]}", name=str(fn.get("name")), arguments=args
                )
            )
        return LlmResponse(
            text=str(message.get("content") or ""),
            tool_calls=calls,
            usage=Usage(
                input_tokens=int(data.get("prompt_eval_count") or 0),
                output_tokens=int(data.get("eval_count") or 0),
            ),
            provider=self.name,
            model=str(data.get("model") or self.cfg.ollama_model),
            stop_reason="tool_use" if calls else str(data.get("done_reason") or "stop"),
        )
