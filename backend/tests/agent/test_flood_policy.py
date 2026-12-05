"""ADR-0016: a sustained flood from an outside endpoint may lead to block_sender (after approval);
a short burst stays monitor. The flood is measured by the traffic statistics, never guessed."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from agent.config import AgentConfig
from agent.decide import decide
from agent.evals.reference import reference_script
from agent.flood import FloodPolicy, longest_flood_run, sustained_flooders
from agent.llm.scripted import ScriptedLlm
from agent.service import AgentService, AlertTrigger
from agent.tools.backend import DbToolBackend
from agent.tools.models import BundleModelProvider
from agent.tools.schemas import TrafficStatsArgs
from app.config import ConfigError
from dronenet_common import MavMessage, streams
from tests.agent.conftest import MINI_CTX
from tests.agent.support import AGENT_CFG, analyst, build_agent
from tests.conftest import Api
from tests.factories import make_alert, make_message, persist, xadd

T0 = 1_764_757_000.25  # a quarter past a whole second: the flood straddles the 1 s buckets
RATE_HZ = 50
FLOODER = {"src_ip": "127.0.0.1", "src_port": 14900, "sys_id": 40}
CTX: Any = None


# ── the measure ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("per_second", "expected"),
    [
        ({}, 0),
        ({10: 5, 11: 6}, 0),  # below the rate
        ({10: 25}, 1),
        ({10: 25, 11: 30, 12: 21}, 3),
        ({10: 25, 11: 30, 13: 40, 14: 40}, 2),  # a gap (second 12 absent) breaks the run
        ({10: 25, 11: 5, 12: 30, 13: 30, 14: 30}, 3),  # so does a slow second
    ],
)
def test_longest_flood_run(per_second: dict[int, int], expected: int) -> None:
    assert longest_flood_run(per_second, 20.0) == expected


def test_sustained_flooders_are_outside_endpoints_at_the_sustained_length() -> None:
    policy = FloodPolicy(sustained_s=3)
    endpoints = [
        {"src_ip": "127.0.0.1", "src_port": 14900, "known": False, "flood_s": 3},
        {"src_ip": "127.0.0.1", "src_port": 14901, "known": False, "flood_s": 2},
        {"src_ip": "127.0.0.1", "src_port": 14550, "known": True, "flood_s": 9},  # the GCS
    ]
    assert sustained_flooders(endpoints, policy) == {("127.0.0.1", 14900)}


def test_policy_from_env_and_its_limits() -> None:
    cfg = AgentConfig.from_env(
        {"AGENT_FLOOD_RATE_PER_S": "30", "AGENT_FLOOD_SUSTAINED_S": "4", "AGENT_FLOOD_HOLD_S": "5"}
    )
    assert cfg.flood == FloodPolicy(rate_per_s=30.0, sustained_s=4, hold_s=5.0)
    assert AgentConfig.from_env({}).flood == FloodPolicy()
    for bad in (
        {"AGENT_FLOOD_RATE_PER_S": "0"},
        {"AGENT_FLOOD_SUSTAINED_S": "1"},
        {"AGENT_FLOOD_HOLD_S": "2"},  # shorter than the sustained length: could never be seen
    ):
        with pytest.raises(ConfigError, match="AGENT_FLOOD"):
            AgentConfig.from_env(bad)
    assert FloodPolicy().stats_until("flooding", 100.0) == 104.0
    assert FloodPolicy().stats_until("replay", 100.0) == 100.0


# ── the guardrail ───────────────────────────────────────────────────────────────
def _decide(**kw: Any) -> Any:
    evidence = [{"msg": {"src_ip": "127.0.0.1", "src_port": 14900, "sys_id": 40}}]
    args: dict[str, Any] = {
        "attack_type": "flooding",
        "score": 0.99,
        "recommendation": "block_sender",
        "checker_ok": True,
        "evidence": evidence,
        "protected": MINI_CTX.known_endpoints,
        "threshold": 0.5,
    }
    return decide(**(args | kw))


def test_a_flood_block_needs_a_sustained_flooder_in_the_evidence() -> None:
    sustained = _decide(sustained_flooders=frozenset({("127.0.0.1", 14900)}))
    assert (sustained.action, sustained.guardrails) == ("block_sender", [])
    burst = _decide(sustained_flooders=frozenset())
    assert burst.action == "monitor"
    assert "short burst stays monitor (ADR-0016)" in burst.guardrails[0]
    other = _decide(sustained_flooders=frozenset({("127.0.0.1", 15555)}))  # not in the evidence
    assert other.action == "monitor"
    no_stats = _decide()
    assert no_stats.action == "monitor"
    assert "no traffic statistics show a sustained flood" in no_stats.guardrails[0]
    # Other attack types are not affected by the flood rule.
    assert _decide(attack_type="command_injection").action == "block_sender"


# ── the statistics and the whole graph, on a seeded flood ──────────────────────
def _flood(seconds: float, start: float = T0) -> list[tuple[str, MavMessage]]:
    out = []
    for k in range(int(seconds * RATE_HZ)):
        ts = round(start + k / RATE_HZ, 6)
        out.append(
            (
                f"{int(ts * 1000)}-{k % 7}",
                make_message(
                    f"{int(ts * 1000)}-{k % 7}",
                    ts,
                    src_port=FLOODER["src_port"],
                    sys_id=FLOODER["sys_id"],
                    msg_id=0,
                    msg_type="HEARTBEAT",
                    length=9,
                    payload={"type": 6, "autopilot": 8},
                ),
            )
        )
    return out


async def _seed_flood(api: Api, seconds: float) -> Any:
    flood = _flood(seconds)
    await persist(api.state, messages=flood)
    alert = make_alert(
        [sid for sid, _ in flood[:5]],
        ts=round(T0 + 0.3, 3),
        attack_type="flooding",
        score=0.97,
        affected_components=["cmp_telemetry"],
    )
    await persist(api.state, alerts=[alert])
    return alert


async def test_stats_measure_each_endpoints_flood(api: Api) -> None:
    await persist(api.state, messages=_flood(6.0))
    tools = DbToolBackend(api.state, feature_context=MINI_CTX, flood=FloodPolicy())
    r = await tools.get_traffic_stats(TrafficStatsArgs(drone_id=1, seconds=60, until=T0 + 10), CTX)
    (e,) = r.endpoints
    assert (e.src_port, e.known, e.messages) == (14900, False, 6 * RATE_HZ)
    assert e.first_ts == pytest.approx(T0)
    assert e.last_ts == pytest.approx(T0 + 6 - 1 / RATE_HZ)
    assert e.peak_per_s == RATE_HZ
    # Seconds X (37 msgs from .25), X+1 ... X+5 (50 each), X+6 (13 msgs, below 20): 6 seconds.
    assert e.flood_s == 6
    assert (r.flood_rate_per_s, r.flood_sustained_s) == (20.0, 3)
    burst = await tools.get_traffic_stats(
        TrafficStatsArgs(drone_id=1, seconds=60, until=T0 + 0.8), CTX
    )
    assert burst.endpoints[0].flood_s == 1  # 0.55 s of flood so far


@pytest.mark.parametrize(("seconds", "expected"), [(6.0, "block_sender"), (1.0, "monitor")])
async def test_reference_analyst_blocks_a_sustained_flood_but_not_a_burst(
    api: Api, mini_model_dir: Path, seconds: float, expected: str
) -> None:
    alert = await _seed_flood(api, seconds)
    agent, _ = build_agent(api, mini_model_dir, ScriptedLlm(reference_script))
    out = await agent.investigate(alert.alert_id, requested_by="test")
    assert out is not None
    assert out.checker is not None
    assert out.checker["ok"] is True, out.checker
    assert out.decision == expected, out.guardrails
    assert out.guardrails == []  # the analyst itself applies the same rule


async def test_a_model_that_wants_to_block_a_burst_is_overruled(
    api: Api, mini_model_dir: Path
) -> None:
    alert = await _seed_flood(api, 1.0)
    agent, _ = build_agent(api, mini_model_dir, analyst())  # always recommends block_sender
    out = await agent.investigate(alert.alert_id, requested_by="test")
    assert out is not None
    assert out.decision == "monitor"
    assert any("short burst stays monitor" in g for g in out.guardrails), out.guardrails


async def test_the_trigger_holds_only_flooding_investigations(  # type: ignore[no-untyped-def]
    api: Api, mini_model_dir: Path, redis
) -> None:
    api.state.redis = redis
    flood = await _seed_flood(api, 6.0)
    other = make_alert([f"{int(T0 * 1000)}-0"], ts=T0 + 0.5, attack_type="command_injection")
    await persist(api.state, alerts=[other])
    tools = DbToolBackend(
        api.state, models=BundleModelProvider(mini_model_dir), feature_context=MINI_CTX
    )
    service = AgentService(api.state, cfg=AGENT_CFG, llm=analyst(), tools=tools)
    spawned: dict[Any, float] = {}

    def record(alert_id: Any, **kw: Any) -> Any:
        spawned[alert_id] = kw["delay_s"]
        return asyncio.get_running_loop().create_future()

    service.spawn_investigation = record  # type: ignore[method-assign]
    trigger = AlertTrigger(service)
    await trigger.ensure_group()
    await xadd(redis, streams.ALERTS, flood)
    await xadd(redis, streams.ALERTS, other)
    while await trigger.run_once() > 0:
        pass
    assert spawned == {flood.alert_id: AGENT_CFG.flood.hold_s, other.alert_id: 0.0}
