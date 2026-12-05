"""FR-33 / US-A3: blocks expire unless renewed; an admin can unblock or renew at any time.

Every change to a block writes a ``mav:control`` entry (unblock_sender / block_sender with a later
expiry) through the outbox, published strictly in order, and is audited with actor and reason.
"""

from __future__ import annotations

from typing import Any

import asyncpg
import pytest

from tests.blocking_support import (
    ATTACKER,
    REASON,
    DownRedis,
    approve,
    audit_rows,
    control_entries,
    pending,
    seed_alert,
)
from tests.conftest import T0, Api, Users

pytestmark = pytest.mark.integration


async def _blocked(api: Api, analyst_h: dict[str, str], admin_h: dict[str, str]) -> dict[str, Any]:
    a = await pending(api, analyst_h, await seed_alert(api))
    r = await approve(api, admin_h, a["id"])
    assert r.status_code == 200, r.text
    return r.json()["block"]  # type: ignore[no-any-return]


async def _post(api: Api, h: dict[str, str], block_id: str, verb: str, **body: Any):  # type: ignore[no-untyped-def]
    return await api.client.post(
        f"/api/blocks/{block_id}/{verb}", json={"reason": REASON} | body, headers=h
    )


async def test_blocks_are_listed_for_analysts(
    api: Api, analyst_h: dict[str, str], admin_h: dict[str, str]
) -> None:
    b = await _blocked(api, analyst_h, admin_h)
    r = await api.client.get("/api/blocks", params={"status": "active"}, headers=analyst_h)
    assert r.status_code == 200
    assert [x["id"] for x in r.json()["items"]] == [b["id"]]
    assert (await api.client.get(f"/api/blocks/{b['id']}", headers=analyst_h)).json() == b
    r = await api.client.get("/api/blocks", params={"status": "expired"}, headers=analyst_h)
    assert r.json()["items"] == []


async def test_unblock_writes_unblock_sender_after_its_block(
    api: Api,
    analyst_h: dict[str, str],
    admin_h: dict[str, str],
    users: Users,
    pg: asyncpg.Connection,
    redis: Any,
) -> None:
    api.state.redis = redis
    b = await _blocked(api, analyst_h, admin_h)
    api.clock.advance(30)
    r = await _post(api, admin_h, b["id"], "unblock")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["block"]["status"] == "unblocked"
    assert out["block"]["ended_by"] == users.admin_email
    assert out["block"]["ended_at"] == T0 + 30
    assert out["published"] is True
    entries = await control_entries(redis)
    assert [c.action.value for _, c in entries] == ["block_sender", "unblock_sender"]
    unblock = entries[1][1]
    assert unblock.match.model_dump() == ATTACKER
    assert str(unblock.approval_id) == b["approval_id"]  # the decision it undoes
    assert unblock.expires_at > unblock.ts  # contract rule holds for unblocks too
    (row,) = await audit_rows(pg, "block.unblock")
    assert (row["actor"], row["reason"]) == (users.admin_email, REASON)
    again = await _post(api, admin_h, b["id"], "unblock")
    assert again.status_code == 409  # unblocked once


async def test_renew_extends_the_block_and_republishes_it(
    api: Api,
    analyst_h: dict[str, str],
    admin_h: dict[str, str],
    users: Users,
    pg: asyncpg.Connection,
    redis: Any,
) -> None:
    api.state.redis = redis
    b = await _blocked(api, analyst_h, admin_h)
    api.clock.advance(50 * 60)
    admin_h = await api.headers(users.admin_email)  # the access token lives 15 min
    r = await _post(api, admin_h, b["id"], "renew")
    assert r.status_code == 200, r.text
    renewed = r.json()["block"]
    assert renewed["expires_at"] == T0 + 50 * 60 + 60 * 60  # now + blocks.ttl_min
    assert renewed["renewals"] == 1
    entries = await control_entries(redis)
    assert [c.action.value for _, c in entries] == ["block_sender", "block_sender"]
    assert entries[1][1].expires_at == renewed["expires_at"]
    (row,) = await audit_rows(pg, "block.renew")
    assert (row["data"]["from"], row["data"]["to"]) == (b["expires_at"], renewed["expires_at"])
    # an explicit lifetime that would shorten the block is refused
    short = await _post(api, admin_h, b["id"], "renew", minutes=5)
    assert short.status_code == 409


async def test_an_expired_block_can_be_neither_renewed_nor_unblocked(
    api: Api,
    analyst_h: dict[str, str],
    admin_h: dict[str, str],
    users: Users,
    pg: asyncpg.Connection,
) -> None:
    b = await _blocked(api, analyst_h, admin_h)
    api.clock.advance(60 * 60)
    admin_h = await api.headers(users.admin_email)
    for verb in ("renew", "unblock"):
        r = await _post(api, admin_h, b["id"], verb)
        assert r.status_code == 409, verb
    assert await pg.fetchval("SELECT status FROM blocks") == "expired"
    assert await pg.fetchval("SELECT count(*) FROM controls") == 1  # only the original block


async def test_analysts_cannot_unblock_or_renew(
    api: Api, analyst_h: dict[str, str], admin_h: dict[str, str], pg: asyncpg.Connection
) -> None:
    b = await _blocked(api, analyst_h, admin_h)
    for verb in ("renew", "unblock"):
        assert (await _post(api, analyst_h, b["id"], verb)).status_code == 403
    assert await pg.fetchval("SELECT status FROM blocks") == "active"


async def test_outbox_publishes_queued_controls_in_order_once_redis_is_back(
    api: Api, analyst_h: dict[str, str], admin_h: dict[str, str], pg: asyncpg.Connection, redis: Any
) -> None:
    """Redis down while an admin blocks and then unblocks: both decisions stand, and when Redis
    returns the sweep sends them in decision order - the unblock never overtakes its block."""
    from app.jobs import sweep_once

    api.state.redis = DownRedis()
    b = await _blocked(api, analyst_h, admin_h)
    api.clock.advance(1)
    assert (await _post(api, admin_h, b["id"], "unblock")).json()["published"] is False
    assert await pg.fetchval("SELECT count(*) FROM controls WHERE stream_id IS NULL") == 2
    failed = await sweep_once(api.state)
    assert failed.controls_published == 0
    api.state.redis = redis
    done = await sweep_once(api.state)
    assert done.controls_published == 2
    assert [c.action.value for _, c in await control_entries(redis)] == [
        "block_sender",
        "unblock_sender",
    ]
    assert await pg.fetchval("SELECT count(*) FROM controls WHERE stream_id IS NULL") == 0
    assert (await sweep_once(api.state)).controls_published == 0  # nothing twice
    r = await api.client.get("/api/controls", headers=analyst_h)
    assert all(c["stream_id"] and c["published_at"] for c in r.json()["items"])
