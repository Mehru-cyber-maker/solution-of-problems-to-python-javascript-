"""Acceptance (Phase 6): the whole loop, end to end, with the real services.

attack -> sensor -> ``mav:messages`` -> ML fast path -> ``mav:alerts`` -> backend -> Sentinel agent
(auto-investigation; ``LLM_PROVIDER=reference``, the rule-based reference analyst, stands in for
the LLM) -> pending
``block_sender`` approval -> the attacker is still forwarded (a human decides) -> an admin approves
-> ``mav:control`` -> the sensor drops the attacker; drone and GCS keep talking.

Every service is connected to Redis as its own ACL user (NFR-18). The test prints the timeline;
Phase 7 measures latency percentiles properly, this run only shows the loop closes.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import asyncpg
import pytest

from agent.config import AgentConfig
from agent.llm import build_llm
from agent.tools.models import BundleModelProvider
from app.config import BackendConfig
from dronenet_common import Alert, Control, streams
from tests.conftest import Users
from tests.integration.conftest import AclRedis
from tests.integration.stack import (
    ATTACKER_SYS_ID,
    Stack,
    Timeline,
    backend,
    eventually,
    ml_service,
    sensor_stack,
    stream_time,
)

pytestmark = pytest.mark.integration

# The offline reference analyst through the production provider factory (LLM_PROVIDER=reference).
AUTO = AgentConfig(provider="reference", fallback="none", auto_investigate=True)
DETECT_S = 0.5  # the < 500 ms target; Phase 7 reports percentiles
ENFORCE_S = 1.0


def _attack_alert(stack: Stack) -> tuple[str, Alert] | None:
    """The first alert whose evidence includes the attacker's packets."""
    attacker_ids = {
        sid.decode()
        for sid, fields in stack.admin_redis.xrange(streams.MESSAGES)
        if f'"src_port": {stack.attacker.port},' in fields[b"data"].decode()
        or f'"src_port":{stack.attacker.port},' in fields[b"data"].decode()
    }
    for sid, fields in stack.admin_redis.xrange(streams.ALERTS):
        alert = streams.decode_entry(Alert, fields)
        if attacker_ids & set(alert.evidence_msg_ids):
            return sid.decode(), alert
    return None


async def test_attack_to_block_with_a_human_in_the_loop(
    acl_redis: AclRedis,
    monkeypatch: pytest.MonkeyPatch,
    cfg: BackendConfig,
    users: Users,
    pg: asyncpg.Connection,
    mini_model_dir: Path,
) -> None:
    tl = Timeline("full loop")
    llm = build_llm(AUTO, env={})
    async with (
        sensor_stack(acl_redis, monkeypatch) as stack,
        backend(
            stack,
            cfg,
            agent_cfg=AUTO,
            agent_llm=llm,
            model_provider=BundleModelProvider(mini_model_dir),
        ) as api,
    ):
        with ml_service(stack, mini_model_dir) as ml:
            admin = await api.headers(users.admin_email)
            assert await stack.legitimate_traffic_flows()

            # 1. the attack
            t_attack = tl.mark(f"attack: COMMAND_LONG (force disarm) from sys_id {ATTACKER_SYS_ID}")
            stack.attack(3)

            # 2. the ML fast path raises an alert citing the attacker's packets
            async def alerted() -> tuple[str, Alert] | None:
                return _attack_alert(stack)

            found = await eventually(alerted, timeout=5)
            assert found, f"no alert for the attack (ml counters: {dict(ml.metrics.counters)})"
            alert_sid, alert = found
            detect_s = stream_time(alert_sid) - t_attack
            tl.mark(
                f"alert in mav:alerts: {alert.attack_type.value} score {alert.score:.2f} "
                f"({alert.model_version})",
                stream_time(alert_sid),
            )
            assert alert.attack_type.value == "command_injection"
            assert detect_s <= DETECT_S, f"detection took {detect_s:.3f} s"

            # 3. the agent investigates on its own and asks for a block - it cannot block
            async def requested() -> dict[str, Any] | None:
                r = await api.client.get(
                    "/api/approvals", params={"status": "pending"}, headers=admin
                )
                items = [a for a in r.json()["items"] if a["alert_id"] == str(alert.alert_id)]
                return items[0] if items else None

            approval = await eventually(requested, timeout=15)
            assert approval, "the agent did not request a block"
            tl.mark(f"agent requested block_sender ({approval['requested_by'].split(':')[0]})")
            assert approval["requested_by"].startswith("agent:")
            assert approval["target"] == stack.attacker_endpoint  # from evidence, not LLM text
            run_id = approval["requested_by"].split(":", 1)[1]

            # Steps are persisted asynchronously, so the approval row can be visible first.
            async def steps_recorded() -> list[Any]:
                steps = await pg.fetch(
                    "SELECT kind, summary FROM agent_steps WHERE run_id = $1 ORDER BY seq", run_id
                )
                kinds = {s["kind"] for s in steps}
                return list(steps) if {"decision", "approval_request"} <= kinds else []

            steps = await eventually(steps_recorded, timeout=5)
            assert any(s["kind"] == "decision" and "block_sender" in s["summary"] for s in steps)
            assert any(s["kind"] == "approval_request" for s in steps)

            # 4. until a human approves, nothing is blocked
            assert (await stack.attacker_reaches_drone())[0]
            assert stack.admin_redis.xlen(streams.CONTROL) == 0

            # 5. an admin approves; the sensor enforces it
            t_approve = tl.mark("admin approves")
            r = await api.client.post(
                f"/api/approvals/{approval['id']}/approve",
                json={"reason": "agent evidence checked: forged disarm from outside"},
                headers=admin,
            )
            assert r.status_code == 200, r.text
            ((ctl_sid, fields),) = stack.admin_redis.xrange(streams.CONTROL)
            ctl = streams.decode_entry(Control, fields)
            assert ctl.match.model_dump() == stack.attacker_endpoint
            tl.mark("block_sender in mav:control", stream_time(ctl_sid))
            deadline = time.monotonic() + 5
            while True:
                arrived, sent = await stack.attacker_reaches_drone()
                if not arrived or time.monotonic() > deadline:
                    break
            assert not arrived, "the sensor never dropped the attacker"
            tl.mark("sensor drops the attacker", sent)
            assert sent - t_approve <= ENFORCE_S
            assert await stack.legitimate_traffic_flows()

            # the record: alert resolved, decision audited with actor and reason
            status = await pg.fetchval(
                "SELECT status FROM alerts WHERE alert_id = $1", alert.alert_id
            )
            assert status == "resolved"
            actors = await pg.fetch(
                "SELECT actor, action FROM audit_log WHERE action LIKE 'approval.%' ORDER BY id"
            )
            assert [(a["action"]) for a in actors] == ["approval.request", "approval.approve"]
            assert actors[1]["actor"] == users.admin_email
    print("\n" + tl.render())
