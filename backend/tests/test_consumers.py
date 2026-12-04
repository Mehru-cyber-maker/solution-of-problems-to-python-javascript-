"""Redis → PostgreSQL consumers: at-least-once, idempotent, poison skipped (NFR-10, FR-28)."""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from app.config import BackendConfig
from app.consumers import (
    StreamConsumer,
    make_alert_handler,
    persist_agent_steps,
    persist_messages,
)
from dronenet_common import AgentStep, Alert, MavMessage, streams
from tests.conftest import Api, FakeClock, Users, make_api, with_cfg
from tests.factories import fixture_messages, make_alert, make_step, xadd


async def _drain(consumer: StreamConsumer) -> int:
    total = 0
    await consumer.ensure_group()
    while (n := await consumer.run_once()) > 0:
        total += n
    return total


async def test_messages_are_persisted_acked_and_drones_tracked(api: Api, redis, pg) -> None:  # type: ignore[no-untyped-def]
    api.state.redis = redis
    msgs = fixture_messages(300)
    for sid, m in msgs:
        await xadd(redis, streams.MESSAGES, m, sid)
    consumer = StreamConsumer(api.state, streams.MESSAGES, MavMessage, persist_messages)
    assert await _drain(consumer) == 300
    assert await pg.fetchval("SELECT count(*) FROM messages") == 300
    pending = await redis.xpending(streams.MESSAGES, "backend")
    assert pending["pending"] == 0
    drones = await pg.fetch("SELECT drone_id, first_seen, last_seen FROM drones ORDER BY 1")
    assert [d["drone_id"] for d in drones] == [1, 2, 3]
    first_ts = min(m.ts for _, m in msgs if m.drone_id == 1)
    assert drones[0]["first_seen"].timestamp() == pytest.approx(first_ts)


async def test_redelivery_after_a_crash_before_ack_creates_no_duplicates(  # type: ignore[no-untyped-def]
    api: Api, redis, pg
) -> None:
    api.state.redis = redis
    msgs = fixture_messages(50)
    for sid, m in msgs:
        await xadd(redis, streams.MESSAGES, m, sid)
    calls = {"n": 0}

    async def flaky(db, entries):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        await persist_messages(db, entries)
        if calls["n"] == 1:
            raise ConnectionError("simulated crash after the write, before the ack")

    consumer = StreamConsumer(api.state, streams.MESSAGES, MavMessage, flaky)
    await consumer.ensure_group()
    with pytest.raises(ConnectionError):
        await consumer.run_once()
    # Nothing was committed (the transaction rolled back) and nothing was acked.
    assert await pg.fetchval("SELECT count(*) FROM messages") == 0
    assert (await redis.xpending(streams.MESSAGES, "backend"))["pending"] == 50
    # Restart: the consumer re-reads its own pending entries first.
    assert await consumer.run_once(pending=True) == 50
    assert await pg.fetchval("SELECT count(*) FROM messages") == 50
    # A second delivery of the same entries (e.g. claimed by another consumer) changes nothing.
    async with api.state.sessions() as db, db.begin():
        await persist_messages(db, msgs)
    assert await pg.fetchval("SELECT count(*) FROM messages") == 50


async def test_entries_violating_the_contract_are_skipped_and_acked(api: Api, redis, pg) -> None:  # type: ignore[no-untyped-def]
    api.state.redis = redis
    (sid1, good), (sid2, good2) = fixture_messages(2)
    await xadd(redis, streams.MESSAGES, good, sid1)
    await redis.xadd(
        streams.MESSAGES, {"data": json.dumps({"ts": "yesterday"})}, id="1764756000001-5"
    )
    await redis.xadd(streams.MESSAGES, {"other": "field"}, id="1764756000001-6")
    await xadd(redis, streams.MESSAGES, good2, sid2)
    consumer = StreamConsumer(api.state, streams.MESSAGES, MavMessage, persist_messages)
    assert await _drain(consumer) == 4
    assert await pg.fetchval("SELECT count(*) FROM messages") == 2
    assert (await redis.xpending(streams.MESSAGES, "backend"))["pending"] == 0
    metrics = api.state.metrics.render().decode()
    assert 'backend_stream_entries_invalid_total{stream="mav:messages"} 2.0' in metrics


async def test_alert_upsert_merges_evidence_and_keeps_backend_status(api: Api, redis, pg) -> None:  # type: ignore[no-untyped-def]
    api.state.redis = redis
    first = make_alert(["1-0", "2-0"], score=0.8)
    grown = first.model_copy(update={"evidence_msg_ids": ["2-0", "3-0"], "score": 0.95})
    consumer = StreamConsumer(api.state, streams.ALERTS, Alert, make_alert_handler(api.state))
    await xadd(redis, streams.ALERTS, first)
    await _drain(consumer)
    await pg.execute("UPDATE alerts SET status = 'investigating'")
    await xadd(redis, streams.ALERTS, grown)
    await xadd(redis, streams.ALERTS, grown)  # duplicate delivery of the same update
    await _drain(consumer)
    row = await pg.fetchrow("SELECT * FROM alerts")
    assert row["evidence_msg_ids"] == ["1-0", "2-0", "3-0"]
    assert row["score"] == pytest.approx(0.95)
    assert row["updates"] == 2  # the duplicate was a no-op
    assert row["status"] == "investigating"  # the backend owns status after the first insert
    assert await pg.fetchval("SELECT count(*) FROM alerts") == 1


async def test_agent_steps_are_persisted_once_and_served_in_order(  # type: ignore[no-untyped-def]
    api: Api, redis, users: Users
) -> None:
    api.state.redis = redis
    run = uuid.uuid4()
    steps = [make_step(run, seq) for seq in (2, 0, 1)]
    for s in steps:
        await xadd(redis, streams.AGENT_STEPS, s)
    await xadd(redis, streams.AGENT_STEPS, steps[0])  # redelivery of the same step_id
    consumer = StreamConsumer(api.state, streams.AGENT_STEPS, AgentStep, persist_agent_steps)
    assert await _drain(consumer) == 4
    h = await api.headers(users.analyst_email)
    r = await api.client.get(f"/api/agent/runs/{run}/steps", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert [s["seq"] for s in body] == [0, 1, 2]
    for s in body:
        AgentStep.model_validate(s)  # contract-valid
    runs = (await api.client.get("/api/agent/runs", headers=h)).json()
    assert runs[0]["run_id"] == str(run)
    assert runs[0]["steps"] == 3


async def test_running_app_persists_streams_in_the_background(  # type: ignore[no-untyped-def]
    cfg: BackendConfig, redis, redis_url: str, pg, users: Users
) -> None:
    live_cfg = with_cfg(cfg, consumers_enabled=True, redis_url=redis_url, consumer_block_ms=50)
    msgs = fixture_messages(120)
    async for api in make_api(live_cfg, FakeClock()):
        for sid, m in msgs:
            await xadd(redis, streams.MESSAGES, m, sid)
        await xadd(redis, streams.ALERTS, make_alert([msgs[0][0]]))
        for _ in range(100):
            if (
                await pg.fetchval("SELECT count(*) FROM messages") == 120
                and await pg.fetchval("SELECT count(*) FROM alerts") == 1
            ):
                break
            await asyncio.sleep(0.05)
        h = await api.headers(users.analyst_email)
        page = (await api.client.get("/api/messages?limit=500", headers=h)).json()
        assert len(page["items"]) == 120
        alert = (await api.client.get("/api/alerts", headers=h)).json()["items"][0]
        evidence = (
            await api.client.get(f"/api/alerts/{alert['alert_id']}/evidence", headers=h)
        ).json()
        assert [e["id"] for e in evidence] == [msgs[0][0]]
