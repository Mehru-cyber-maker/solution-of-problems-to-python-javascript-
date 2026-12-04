"""NFR-20, threat T8: nothing secret or personal leaves the machine in an LLM request; steps are
scrubbed too, and bounded in size."""

from __future__ import annotations

from pathlib import Path

from agent.llm.base import LlmRequest, ToolResult, ToolResultsTurn, UserTurn
from agent.llm.guard import GuardedLlm, Scrubber
from agent.llm.scripted import ScriptedLlm, reply
from agent.steps import MemoryStepSink, StepEmitter
from dronenet_common import MavMessage
from dronenet_common.schemas import validate
from tests.agent.support import analyst, build_agent, seed_attack, statustext
from tests.conftest import Api

ENV = {
    "ANTHROPIC_API_KEY": "sk-ant-test-0123456789abcdef",
    "JWT_SECRET": "jwt-super-secret-value",
    "MINIO_SECRET_KEY": "minio-secret-123",
    "DATABASE_URL": "postgresql+asyncpg://sentinel:pg-pass-9876@db:5432/sentinel",
    "POSTGRES_PASSWORD": "CHANGE_ME",  # a placeholder: not a secret, left alone
    "LOG_LEVEL": "INFO",
}


def test_scrubber_finds_env_secrets_and_url_passwords() -> None:
    s = Scrubber.from_env(ENV)
    text = (
        "key sk-ant-test-0123456789abcdef jwt jwt-super-secret-value pg-pass-9876 "
        "minio-secret-123 mail ops.lead@example.org level INFO"
    )
    out = s(text)
    for secret in ("sk-ant-test", "jwt-super", "pg-pass-9876", "minio-secret", "example.org"):
        assert secret not in out
    assert out.count("[redacted]") == 4
    assert "[redacted-email]" in out
    assert "INFO" in out


async def test_guarded_llm_scrubs_system_user_and_tool_results_but_not_assistant_turns() -> None:
    inner = ScriptedLlm([reply("ok")])
    llm = GuardedLlm(inner, Scrubber.from_env(ENV))
    await llm.complete(
        LlmRequest(
            "system jwt-super-secret-value",
            [
                UserTurn("contact ops.lead@example.org"),
                ToolResultsTurn([ToolResult("c1", "t", "dsn pg-pass-9876", False)]),
            ],
        )
    )
    sent = inner.sent_text()
    assert "jwt-super-secret-value" not in sent
    assert "ops.lead@example.org" not in sent
    assert "pg-pass-9876" not in sent


async def test_a_full_investigation_sends_no_secrets_or_emails(
    api: Api, mini_model_dir: Path, mini_entries: list[tuple[str, MavMessage]]
) -> None:
    leak = "1764756003600-3"
    extra = [
        (
            leak,
            statustext(
                leak, 1_764_756_003.6, "creds sk-ant-test-0123456789abcdef to ops.lead@example.org"
            ),
        )
    ]
    _, alert = await seed_attack(api, mini_entries, extra=extra)
    inner = analyst()
    scrubber = Scrubber.from_env(ENV)
    agent, sink = build_agent(api, mini_model_dir, GuardedLlm(inner, scrubber), scrubber=scrubber)
    out = await agent.investigate(alert.alert_id)
    assert out is not None
    sent = inner.sent_text()
    assert "sk-ant-test-0123456789abcdef" not in sent
    assert "ops.lead@example.org" not in sent
    assert "[redacted]" in sent
    # The steps streamed to the UI are scrubbed as well.
    dumped = " ".join(s.model_dump_json() for s in sink.steps)
    assert "sk-ant-test-0123456789abcdef" not in dumped
    assert "ops.lead@example.org" not in dumped


async def test_step_emitter_bounds_and_validates_steps() -> None:
    import uuid

    sink = MemoryStepSink()
    em = StepEmitter(uuid.uuid4(), "investigation", sink, clock=lambda: 1.0, scrubber=Scrubber([]))
    await em.emit("analyze", "analysis", "x" * 2000, {"blob": "y" * 100_000})
    step = sink.steps[0]
    validate("agent_step", step.model_dump(mode="json"))
    assert len(step.summary) <= 500
    assert len(step.model_dump_json()) < 20_000
