"""FR-31 / FR-33: the sweep expires approvals (default 15 min) and blocks (default 1 h).

Expiry is bookkeeping: the sensor already stops enforcing a block at ``expires_at`` on its own
clock, so no control is written for it and a backend outage can never extend a block.
"""

from __future__ import annotations

from typing import Any

import asyncpg
import pytest

from app import approvals as wf
from app.jobs import sweep_once
from tests.blocking_support import approve, audit_rows, pending, seed_alert
from tests.conftest import T0, Api

pytestmark = pytest.mark.integration


async def test_pending_approvals_expire_and_their_alert_reopens(
    api: Api, analyst_h: dict[str, str], pg: asyncpg.Connection
) -> None:
    alert = await seed_alert(api)
    a = await pending(api, analyst_h, alert)
    api.clock.advance(15 * 60 - 1)
    assert (await sweep_once(api.state)).expired_approvals == []
    api.clock.advance(1)
    swept = await sweep_once(api.state)
    assert swept.expired_approvals == [a["id"]]
    row = await pg.fetchrow("SELECT status, reason, decided_at FROM approvals")
    assert (row["status"], row["reason"]) == ("expired", wf.EXPIRED_REASON)
    assert row["decided_at"].timestamp() == T0 + 15 * 60
    assert (
        await pg.fetchval("SELECT status FROM alerts WHERE alert_id = $1", alert.alert_id) == "open"
    )
    (row,) = await audit_rows(pg, "approval.expire")
    assert row["actor"] == "system"
    assert row["data"]["alert_status"] == "open"
    assert (await sweep_once(api.state)).expired_approvals == []  # once


async def test_an_alert_with_another_pending_request_keeps_waiting(
    api: Api, analyst_h: dict[str, str], admin_h: dict[str, str], pg: asyncpg.Connection
) -> None:
    alert = await seed_alert(api)
    await pending(api, analyst_h, alert)
    api.clock.advance(14 * 60)
    # a second request for another sender in the same alert, made later
    await pg.execute(
        'UPDATE approvals SET target = \'{"src_ip": "127.0.0.1", "src_port": 15000, '
        '"sys_id": 43}\'::jsonb'
    )
    await pending(api, analyst_h, alert)
    api.clock.advance(60)
    swept = await sweep_once(api.state)
    assert len(swept.expired_approvals) == 1
    status = await pg.fetchval("SELECT status FROM alerts WHERE alert_id = $1", alert.alert_id)
    assert status == "awaiting_approval"


async def test_blocks_expire_without_writing_a_control(
    api: Api, analyst_h: dict[str, str], admin_h: dict[str, str], pg: asyncpg.Connection, redis: Any
) -> None:
    api.state.redis = redis
    a = await pending(api, analyst_h, await seed_alert(api))
    block = (await approve(api, admin_h, a["id"])).json()["block"]
    api.clock.advance(60 * 60)
    swept = await sweep_once(api.state)
    assert swept.expired_blocks == [block["id"]]
    row = await pg.fetchrow("SELECT status, ended_at, ended_by, end_reason FROM blocks")
    assert (row["status"], row["ended_by"], row["end_reason"]) == ("expired", "system", "expired")
    assert row["ended_at"].timestamp() == block["expires_at"]  # when the sensor let go
    assert await pg.fetchval("SELECT count(*) FROM controls") == 1
    assert await redis.xlen("mav:control") == 1
    (row,) = await audit_rows(pg, "block.expire")
    assert row["actor"] == "system"


async def test_the_sweep_publishes_a_settings_snapshot_at_start(api: Api, redis: Any) -> None:
    from dronenet_common import DetectionSettings, streams

    api.state.redis = redis
    assert api.state.settings_dirty  # due at start-up
    swept = await sweep_once(api.state)
    assert swept.settings_published is True
    assert api.state.settings_dirty is False
    ((_, fields),) = await redis.xrange(streams.SETTINGS)
    snap = streams.decode_entry(DetectionSettings, fields)
    assert snap.rules.unknown_sysid_command is True
    assert (await sweep_once(api.state)).settings_published is None  # not due again


async def test_the_background_sweeper_runs_when_enabled(cfg: Any, clock: Any, redis: Any) -> None:
    import asyncio
    import dataclasses

    from tests.conftest import make_api

    fast = dataclasses.replace(cfg, sweep_enabled=True, sweep_interval_s=0.5)
    async for api in make_api(fast, clock, redis=redis):
        assert any(t.get_name() == "approval-sweep" for t in api.state.background)
        for _ in range(50):
            if await redis.xlen("mav:settings"):
                break
            await asyncio.sleep(0.05)
        assert await redis.xlen("mav:settings") == 1
