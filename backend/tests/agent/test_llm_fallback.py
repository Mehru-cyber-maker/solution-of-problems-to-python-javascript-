"""FR-48: the provider layer — Anthropic request shape, Ollama payload/parse, the fallback
chain with cool-down, configuration, and the cost per investigation (FR-50).

No network: the clients are faked."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from agent.config import AgentConfig
from agent.llm import build_llm
from agent.llm.anthropic_llm import SERVER_FALLBACK_BETA, AnthropicLlm
from agent.llm.base import (
    AssistantTurn,
    LlmRefused,
    LlmRequest,
    LlmUnavailable,
    ToolDef,
    ToolResult,
    ToolResultsTurn,
    Usage,
    UserTurn,
)
from agent.llm.guard import FallbackLlm, GuardedLlm
from agent.llm.ollama_llm import OllamaLlm
from agent.llm.scripted import DownLlm, ScriptedLlm, reply
from agent.pricing import RunUsage, cost_usd, load_prices
from app.config import ConfigError

CFG = AgentConfig()
TOOL = ToolDef("get_traffic_stats", "stats", {"type": "object", "properties": {}})


# ── Anthropic ───────────────────────────────────────────────────────────────────
class _Block(SimpleNamespace):
    def to_dict(self, mode: str = "python") -> dict[str, Any]:
        return dict(self.__dict__)


class _FakeMessages:
    def __init__(self, result: Any) -> None:
        self.result = result
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _client(result: Any) -> Any:
    return SimpleNamespace(beta=SimpleNamespace(messages=_FakeMessages(result)))


def _message(content: list[_Block], stop: str = "end_turn", **extra: Any) -> Any:
    usage = SimpleNamespace(
        input_tokens=1200, output_tokens=300, cache_read_input_tokens=900,
        cache_creation_input_tokens=100,
    )  # fmt: skip
    return SimpleNamespace(
        content=content, stop_reason=stop, model="claude-opus-5-5", usage=usage, **extra
    )


def test_anthropic_request_shape() -> None:
    llm = AnthropicLlm(CFG, client=_client(None))
    req = LlmRequest("SYS", [UserTurn("hi")], tools=[TOOL], json_schema={"type": "object"})
    kw = llm.request_kwargs(req)
    assert kw["model"] == "claude-opus-5-5"
    assert kw["thinking"] == {"type": "adaptive"}
    assert kw["output_config"] == {
        "effort": CFG.anthropic_effort,
        "format": {"type": "json_schema", "schema": {"type": "object"}},
    }
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert kw["cache_control"] == {"type": "ephemeral"}
    assert kw["tool_choice"] == {"type": "auto"}  # forced tool use is rejected by the API
    assert kw["tools"][0]["input_schema"] == TOOL.input_schema
    assert kw["betas"] == [SERVER_FALLBACK_BETA]
    assert kw["fallbacks"] == "default"
    assert "temperature" not in kw
    off = AnthropicLlm(AgentConfig(anthropic_server_fallback="off"), client=_client(None))
    kw_off = off.request_kwargs(LlmRequest("SYS", [UserTurn("hi")]))
    assert "betas" not in kw_off
    assert "fallbacks" not in kw_off
    assert "tools" not in kw_off


async def test_anthropic_parses_text_tools_usage_and_round_trips_raw_blocks() -> None:
    blocks = [
        _Block(type="thinking", thinking="…", signature="sig"),
        _Block(type="text", text="Checking."),
        _Block(type="tool_use", id="toolu_1", name="get_traffic_stats", input={"drone_id": 1}),
    ]
    client = _client(_message(blocks, stop="tool_use"))
    llm = AnthropicLlm(CFG, client=client)
    resp = await llm.complete(LlmRequest("SYS", [UserTurn("hi")], tools=[TOOL]))
    assert resp.text == "Checking."
    assert [(c.id, c.name, c.arguments) for c in resp.tool_calls] == [
        ("toolu_1", "get_traffic_stats", {"drone_id": 1})
    ]
    assert resp.usage == Usage(1200, 300, 900, 100)
    assert resp.provider == "anthropic"
    # The next request passes the assistant blocks back unchanged (thinking included) and puts
    # all tool results in ONE user message.
    turns = [
        UserTurn("hi"),
        AssistantTurn(resp),
        ToolResultsTurn([ToolResult("toolu_1", "get_traffic_stats", "data", False)]),
    ]
    msgs = llm.request_kwargs(LlmRequest("SYS", turns))["messages"]
    assert msgs[1] == {"role": "assistant", "content": [b.to_dict() for b in blocks]}
    assert msgs[2]["content"][0]["tool_use_id"] == "toolu_1"
    # A turn produced by another provider is rebuilt from neutral fields.
    other = reply("x", calls=[("get_traffic_stats", {})], provider="ollama")
    rebuilt = llm.request_kwargs(LlmRequest("S", [UserTurn("q"), AssistantTurn(other)]))
    assert rebuilt["messages"][1]["content"][1]["type"] == "tool_use"


async def test_anthropic_errors_and_refusals_map_to_neutral_exceptions() -> None:
    import anthropic

    down = anthropic.APIConnectionError(request=httpx.Request("POST", "https://example.invalid"))
    with pytest.raises(LlmUnavailable, match="APIConnectionError"):
        await AnthropicLlm(CFG, client=_client(down)).complete(LlmRequest("S", [UserTurn("q")]))
    refused = _message([], stop="refusal", stop_details=SimpleNamespace(category="cyber"))
    with pytest.raises(LlmRefused, match="cyber"):
        await AnthropicLlm(CFG, client=_client(refused)).complete(LlmRequest("S", [UserTurn("q")]))


# ── Ollama ──────────────────────────────────────────────────────────────────────
async def test_ollama_payload_and_response_parsing() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "model": "llama3.1:8b",
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"function": {"name": "get_traffic_stats", "arguments": '{"drone_id": 2}'}}
                    ],
                },
                "prompt_eval_count": 800,
                "eval_count": 50,
                "done_reason": "stop",
            },
        )

    cfg = AgentConfig(ollama_url="http://ollama.local:11434/")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        llm = OllamaLlm(cfg, client=client)
        resp = await llm.complete(
            LlmRequest("SYS", [UserTurn("q")], tools=[TOOL], json_schema={"type": "object"})
        )
    body = seen[0]
    assert body["messages"][0] == {"role": "system", "content": "SYS"}
    assert body["stream"] is False
    assert body["options"]["temperature"] == 0
    assert body["tools"][0]["function"]["name"] == "get_traffic_stats"
    assert body["format"] == {"type": "object"}
    assert resp.tool_calls[0].arguments == {"drone_id": 2}
    assert resp.usage == Usage(800, 50)
    assert (resp.provider, resp.model) == ("ollama", "llama3.1:8b")


async def test_ollama_http_errors_are_unavailable() -> None:
    transport = httpx.MockTransport(lambda _r: httpx.Response(503, text="loading"))
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(LlmUnavailable, match="ollama"):
            await OllamaLlm(CFG, client=client).complete(LlmRequest("S", [UserTurn("q")]))


# ── fallback chain ──────────────────────────────────────────────────────────────
async def test_fallback_uses_the_next_provider_and_cools_the_failed_one_down() -> None:
    now = [0.0]
    primary = DownLlm()
    primary.name = "anthropic"
    second = ScriptedLlm([reply("a"), reply("b"), reply("c")], name="ollama")
    chain = FallbackLlm([primary, second], cooldown_s=60, clock=lambda: now[0])
    calls = {"n": 0}
    orig = primary.complete

    async def counting(req: LlmRequest) -> Any:
        calls["n"] += 1
        return await orig(req)

    primary.complete = counting  # type: ignore[method-assign]
    req = LlmRequest("S", [UserTurn("q")])
    assert (await chain.complete(req)).text == "a"
    assert (await chain.complete(req)).text == "b"
    assert calls["n"] == 1  # skipped while cooling down: one timeout per outage, not per call
    now[0] = 61.0
    assert (await chain.complete(req)).text == "c"
    assert calls["n"] == 2


async def test_all_providers_down_and_refusals_are_final() -> None:
    with pytest.raises(LlmUnavailable):
        await FallbackLlm([DownLlm()]).complete(LlmRequest("S", [UserTurn("q")]))
    refusing = ScriptedLlm([LlmRefused("no")], name="anthropic")
    backup = ScriptedLlm([reply("should not be used")], name="ollama")
    with pytest.raises(LlmRefused):
        await FallbackLlm([refusing, backup]).complete(LlmRequest("S", [UserTurn("q")]))
    assert backup.requests == []


def test_build_llm_and_config_validation() -> None:
    assert build_llm(AgentConfig(provider="none", fallback="none")) is None
    chain = build_llm(AgentConfig(provider="anthropic", fallback="ollama"), env={})
    assert isinstance(chain, GuardedLlm)
    assert chain.name == "anthropic+ollama"
    single = build_llm(AgentConfig(provider="ollama", fallback="ollama"), env={})
    assert single is not None
    assert single.name == "ollama"
    offline = build_llm(AgentConfig(provider="reference", fallback="none"), env={})
    assert offline is not None
    assert offline.name == "reference"
    cfg = AgentConfig.from_env(
        {"LLM_PROVIDER": "OLLAMA", "LLM_FALLBACK": "none", "AGENT_MAX_STEPS": "5"}
    )
    assert (cfg.provider, cfg.fallback, cfg.max_steps) == ("ollama", "none", 5)
    for bad in (
        {"provider": "gpt"},
        {"anthropic_effort": "extreme"},
        {"anthropic_server_fallback": "maybe"},
        {"max_steps": 0},
        {"concurrency": 99},
    ):
        with pytest.raises(ConfigError):
            AgentConfig(**bad).validate()  # type: ignore[arg-type]
    AgentConfig().validate()


# ── cost per investigation ──────────────────────────────────────────────────────
def test_cost_line_and_prices() -> None:
    u = RunUsage(prices=load_prices())
    assert "none (deterministic report)" in u.cost_line()
    u.add("anthropic", "claude-opus-5-5", Usage(10_000, 2_000, 50_000, 5_000))
    u.add("ollama", "llama3.1:8b", Usage(4_000, 500))
    # 10k*4 + 2k*20 + 50k*0.2 + 5k*5 = 40k + 40k + 10k + 25k = 115,000 / 1e6
    assert u.cost_usd == pytest.approx(0.115)
    line = u.cost_line()
    assert "2 call(s)" in line
    assert "14,000 input + 2,500 output tokens" in line
    assert "$0.1150" in line
    assert "as of 2026-11" in line
    assert u.to_dict()["models"] == ["anthropic/claude-opus-5-5", "ollama/llama3.1:8b"]
    assert cost_usd("anthropic", "unknown-model", Usage(1, 1), load_prices()) is None
    u.add("anthropic", "unknown-model", Usage(1, 1))
    assert "price unknown" in u.cost_line()  # never guessed
    custom = load_prices('{"my-model": [1, 2, 0, 0]}')
    assert cost_usd("anthropic", "my-model", Usage(1_000_000, 0), custom) == 1.0
    with pytest.raises(ValueError, match="need"):
        load_prices('{"m": [1, 2]}')


async def test_reference_provider_answers_offline_and_keeps_nothing() -> None:
    """LLM_PROVIDER=reference (Phase 7 e2e, key-less demos): labelled, free, stateless."""
    from agent.llm.base import LlmRequest, UserTurn
    from agent.llm.reference_llm import ReferenceLlm

    llm = ReferenceLlm()
    req = LlmRequest(system="Sentinel", turns=[UserTurn("no evidence here")], tools=[])
    out = await llm.complete(req)
    assert (out.provider, out.model) == ("reference", "reference-1")
    assert out.usage.input_tokens == out.usage.output_tokens == 0
    assert vars(llm) == {}  # no request history in a long-running backend
