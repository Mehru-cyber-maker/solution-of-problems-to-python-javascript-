"""Shared helpers for the Sentinel agent tests: a seeded attack, a scripted analyst, the agent."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from agent.config import AgentConfig
from agent.llm.base import LlmRequest, LlmResponse
from agent.llm.guard import Scrubber
from agent.llm.scripted import ScriptedLlm, json_reply, reply
from agent.prompts import CHAT_SYSTEM
from agent.runner import SentinelAgent
from agent.steps import MemoryStepSink
from agent.store import DbAgentStore
from agent.tools.backend import DbToolBackend
from agent.tools.models import BundleModelProvider
from dronenet_common import Alert, MavMessage
from tests.agent.conftest import MINI_CTX
from tests.conftest import Api
from tests.factories import make_alert, make_message, persist

# Mini dataset run "ds-command_injection-0-1": sys_id 40 on 127.0.0.1:14900 attacks drone 1.
ATTACK_START, ATTACK_END = 1_764_756_001.999, 1_764_756_008.0
ATTACKER = {"src_ip": "127.0.0.1", "src_port": 14900, "sys_id": 40}
ALERT_TS = round(ATTACK_START + 3.0, 1)
ALERT_SCORE = 0.97

AGENT_CFG = AgentConfig(provider="none", fallback="none", auto_investigate=False)

Analysis = dict[str, Any]


def attacker_ids(run: list[tuple[str, MavMessage]]) -> list[str]:
    return [sid for sid, m in run if m.src_port == 14900]


async def seed_attack(
    api: Api,
    entries: list[tuple[str, MavMessage]],
    *,
    extra: list[tuple[str, MavMessage]] = (),  # type: ignore[assignment]
    evidence: list[str] | None = None,
    **alert_changes: Any,
) -> tuple[list[tuple[str, MavMessage]], Alert]:
    """The mini attack run (2 s before to 1 s after) plus ``extra`` messages, and an open alert
    whose evidence is the attacker's first five messages (plus the extra ones)."""
    run = [(sid, m) for sid, m in entries if ATTACK_START - 2 <= m.ts <= ATTACK_END + 1]
    await persist(api.state, messages=[*run, *extra])
    ev = evidence if evidence is not None else attacker_ids(run)[:5] + [sid for sid, _ in extra]
    alert_changes.setdefault("score", ALERT_SCORE)  # above the mini bundle's threshold (~0.92)
    alert = make_alert(ev, ts=ALERT_TS, drone_id=1, **alert_changes)
    await persist(api.state, alerts=[alert])
    return run, alert


def statustext(stream_id: str, ts: float, text: str, **changes: Any) -> MavMessage:
    """A STATUSTEXT from the attacker's endpoint carrying ``text`` (an injection attempt)."""
    fields = {
        "msg_type": "STATUSTEXT",
        "msg_id": 253,
        "src_port": ATTACKER["src_port"],
        "sys_id": ATTACKER["sys_id"],
        "drone_id": 1,
        "direction": "unknown",
        "payload": {"severity": 6, "text": text, "id": 0, "chunk_seq": 0},
        **changes,
    }
    return make_message(stream_id, ts, **fields)


# ── the scripted analyst ────────────────────────────────────────────────────────
def evidence_ids(req: LlmRequest) -> list[str]:
    """Stream IDs of the alert's evidence, read from the alert block the model is shown."""
    for turn in req.turns:
        text = getattr(turn, "text", "")
        start = text.find('<untrusted_data ref="alert" source="alert">\n')
        if start >= 0:
            body = text[start:].split("\n", 2)[1]
            return list(json.loads(body)["result"]["evidence_msg_ids"])
    return []


def good_analysis(req: LlmRequest, recommendation: str = "block_sender") -> Analysis:
    """An analysis that passes the citation checker: every number comes from what it cites."""
    first = evidence_ids(req)[0]
    return {
        "summary": "Command injection from 127.0.0.1:14900 against drone 1 [alert].",
        "findings": [
            {
                "claim": "The deployed model flagged command_injection with score 0.97.",
                "citations": ["alert"],
            },
            {
                "claim": "Sender 127.0.0.1:14900 used sys_id 40, which is not a configured system.",
                "citations": [f"msg:{first}"],
            },
        ],
        "recommendation": recommendation,
        "confidence": "high",
        "rationale": "An unknown sender is issuing unsigned commands to drone 1 [alert].",
    }


AnalysisFn = Callable[[LlmRequest, int], Analysis | LlmResponse | Exception]


def analyst(
    analysis: AnalysisFn | None = None,
    *,
    gather: Callable[[LlmRequest, int], LlmResponse | Exception] | None = None,
    chat: Callable[[LlmRequest, int], LlmResponse | Exception] | None = None,
) -> ScriptedLlm:
    """A ScriptedLlm that dispatches on the request purpose.

    ``analysis(req, k)`` answers the k-th analyze/revise call (k=0 analyze, k=1 revise);
    ``gather(req, k)`` the k-th gather call (default: "evidence is sufficient", no tools).
    """
    counts: dict[str, int] = {}

    def script(req: LlmRequest, _n: int) -> LlmResponse | Exception:
        if req.system.endswith(CHAT_SYSTEM[-80:]):
            kind = "chat"
        elif req.purpose in ("analyze", "revise"):
            kind = "analysis"
        else:
            kind = req.purpose
        k = counts.get(kind, 0)
        counts[kind] = k + 1
        if kind == "analysis":
            out = (analysis or (lambda r, _k: good_analysis(r)))(req, k)
            return json_reply(out) if isinstance(out, dict) else out
        if kind == "gather":
            return gather(req, k) if gather else reply("The evidence is sufficient.")
        if chat is not None:
            return chat(req, k)
        return reply("No answer scripted.")

    return ScriptedLlm(script)


def build_agent(
    api: Api,
    mini_model_dir: Path,
    llm: Any,
    *,
    sink: Any = None,
    cfg: AgentConfig = AGENT_CFG,
    scrubber: Scrubber | None = None,
) -> tuple[SentinelAgent, Any]:
    sink = sink if sink is not None else MemoryStepSink()
    tools = DbToolBackend(
        api.state, models=BundleModelProvider(mini_model_dir), feature_context=MINI_CTX
    )
    agent = SentinelAgent(
        cfg=cfg,
        tools=tools,
        store=DbAgentStore(api.state.sessions, api.state.clock),
        llm=llm,
        sink=sink,
        protected=lambda: MINI_CTX.known_endpoints,
        clock=api.state.clock,
        scrubber=scrubber or Scrubber([]),
        metrics=api.state.metrics,
    )
    return agent, sink


def new_id() -> uuid.UUID:
    return uuid.uuid4()
