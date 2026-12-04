"""Acceptance (Phase 6, FR-32/FR-33/NFR-5): an approved block stops the attacker at the proxy.

Real sensor + real backend over a real (ACL'd) Redis: attacker packets reach the drone while a
block is only requested; within 1 s of the admin's approval the sensor drops them, the drone and
GCS keep talking; within 1 s of an unblock the attacker's packets flow again. A rejected request
never blocks anything. The alert is written as the ML service would (as ACL user ``ml``) and cites
the attacker's real ``mav:messages`` entries, so the block target comes from captured evidence.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

import asyncpg
import pytest
import redis

from app.config import BackendConfig
from dronenet_common import SCHEMA_VERSION, Alert, Control, streams
from tests.conftest import Users
from tests.integration.conftest import AclRedis
from tests.integration.stack import (
    ATTACKER_SYS_ID,
    Stack,
    Timeline,
    backend,
    eventually,
    sensor_stack,
    stream_time,
)

pytestmark = pytest.mark.integration

ENFORCE_S = 1.0  # NFR-5


async def _evidence_ids(stack: Stack, pg: asyncpg.Connection, n: int) -> list[str]:
    """The attacker's messages, once the backend has stored them (stream IDs, oldest first)."""

    async def stored() -> list[str]:
        rows = await pg.fetch(
            "SELECT msg_id FROM messages WHERE sys_id = $1 AND src_port = $2 ORDER BY msg_id",
            ATTACKER_SYS_ID,
            stack.attacker.port,
        )
        return [r["msg_id"] for r in rows] if len(rows) >= n else []

    ids = await eventually(stored)
    assert ids, "the backend never stored the attacker's messages"
    return list(ids)


async def _publish_alert(stack: Stack, evidence: list[str]) -> Alert:
    """What the ML service's fast path writes for this attack, as the ``ml`` ACL user."""
    alert = Alert(
        schema_version=SCHEMA_VERSION,
        alert_id=uuid.uuid4(),
        ts=time.time(),
        drone_id=1,
        attack_type="command_injection",
        score=1.0,
        evidence_msg_ids=evidence,
        shap_top_features=[["unknown_sys_id_count", 1.0]],
        model_version="rules-fastpath",
        affected_components=["cmp_fc"],
        status="open",
    )
    ml = redis.Redis.from_url(stack.acl.url("ml"))
    ml.xadd(streams.ALERTS, streams.encode_entry(alert))
    ml.close()
    return alert


def _controls(stack: Stack) -> list[tuple[str, Control]]:
    return [
        (sid.decode(), streams.decode_entry(Control, fields))
        for sid, fields in stack.admin_redis.xrange(streams.CONTROL)
    ]


async def _until(stack: Stack, *, reaches: bool, since: float) -> float:
    """Probe every ~100 ms; the send time of the first probe with the wanted outcome."""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        arrived, sent = await stack.attacker_reaches_drone()
        if arrived == reaches:
            return sent - since
    raise AssertionError(f"attacker traffic never {'resumed' if reaches else 'stopped'}")


async def _alert_open(stack: Stack, pg: asyncpg.Connection, tl: Timeline) -> Alert:
    stack.attack(3)
    tl.mark(f"attack: 3x COMMAND_LONG from sys_id {ATTACKER_SYS_ID} at :{stack.attacker.port}")
    evidence = await _evidence_ids(stack, pg, 3)
    tl.mark("backend stored the attacker's packets")
    alert = await _publish_alert(stack, evidence)

    async def stored() -> bool:
        return bool(await pg.fetchval("SELECT 1 FROM alerts WHERE alert_id = $1", alert.alert_id))

    assert await eventually(stored)
    tl.mark("alert stored")
    return alert


async def test_approve_stops_the_attacker_within_1s_and_unblock_lets_it_through_again(
    acl_redis: AclRedis,
    monkeypatch: pytest.MonkeyPatch,
    cfg: BackendConfig,
    users: Users,
    pg: asyncpg.Connection,
) -> None:
    tl = Timeline("block flow")
    async with sensor_stack(acl_redis, monkeypatch) as stack, backend(stack, cfg) as api:
        analyst = await api.headers(users.analyst_email)
        admin = await api.headers(users.admin_email)
        assert await stack.legitimate_traffic_flows()
        alert = await _alert_open(stack, pg, tl)

        r = await api.client.post(
            "/api/approvals",
            json={"alert_id": str(alert.alert_id), "reason": "unknown sender disarming drone 1"},
            headers=analyst,
        )
        assert r.status_code == 200, r.text
        assert r.json()["outcome"] == "pending_approval"
        approval = r.json()["approval"]
        assert approval["target"] == stack.attacker_endpoint  # from the evidence packets
        tl.mark("analyst requested a block")
        # requested is not blocked: a human decides first
        assert (await stack.attacker_reaches_drone())[0]
        assert _controls(stack) == []

        t_approve = tl.mark("admin approves")
        r = await api.client.post(
            f"/api/approvals/{approval['id']}/approve",
            json={"reason": "confirmed: forged disarm from outside the system"},
            headers=admin,
        )
        assert r.status_code == 200, r.text
        assert r.json()["published"] is True
        block = r.json()["block"]
        ((sid, ctl),) = _controls(stack)
        assert ctl.action.value == "block_sender"
        assert ctl.match.model_dump() == stack.attacker_endpoint
        tl.mark("block_sender in mav:control", stream_time(sid))
        enforce_s = await _until(stack, reaches=False, since=t_approve)
        tl.mark("sensor drops the attacker", t_approve + enforce_s)
        assert enforce_s <= ENFORCE_S, f"block enforced after {enforce_s:.3f} s"
        assert await stack.legitimate_traffic_flows()  # drone and GCS unaffected

        t_unblock = tl.mark("admin unblocks")
        r = await api.client.post(
            f"/api/blocks/{block['id']}/unblock",
            json={"reason": "drill over"},
            headers=admin,
        )
        assert r.status_code == 200, r.text
        resume_s = await _until(stack, reaches=True, since=t_unblock)
        tl.mark("attacker traffic forwarded again", t_unblock + resume_s)
        assert resume_s <= ENFORCE_S, f"unblock took effect after {resume_s:.3f} s"
        assert [c.action.value for _, c in _controls(stack)] == ["block_sender", "unblock_sender"]
        assert await stack.legitimate_traffic_flows()
    print("\n" + tl.render())


async def test_a_rejected_request_never_blocks(
    acl_redis: AclRedis,
    monkeypatch: pytest.MonkeyPatch,
    cfg: BackendConfig,
    users: Users,
    pg: asyncpg.Connection,
) -> None:
    tl = Timeline("rejected request")
    async with sensor_stack(acl_redis, monkeypatch) as stack, backend(stack, cfg) as api:
        analyst = await api.headers(users.analyst_email)
        admin = await api.headers(users.admin_email)
        alert = await _alert_open(stack, pg, tl)
        r = await api.client.post(
            "/api/approvals",
            json={"alert_id": str(alert.alert_id), "reason": "looks hostile"},
            headers=analyst,
        )
        approval: dict[str, Any] = r.json()["approval"]
        r = await api.client.post(
            f"/api/approvals/{approval['id']}/reject",
            json={"reason": "authorised maintenance laptop", "alert_status": "dismissed"},
            headers=admin,
        )
        assert r.status_code == 200, r.text
        await asyncio.sleep(0.3)
        assert (await stack.attacker_reaches_drone())[0]
        assert _controls(stack) == []
