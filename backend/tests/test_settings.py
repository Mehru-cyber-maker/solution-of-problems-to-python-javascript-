"""FR-26 / FR-35 / US-A4: admins change settings at runtime (reason required, audited per key with
old and new value); detection settings reach the ML service as a ``mav:settings`` snapshot
(ADR-0008); nothing needs a restart."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import asyncpg
import pytest

from app import settings_registry as reg
from app.jobs import sweep_once
from dronenet_common import DetectionSettings, streams
from dronenet_common.schemas import validate
from tests.blocking_support import DownRedis, audit_rows
from tests.conftest import T0, Api, Users

pytestmark = pytest.mark.integration

REASON = "tuning after the replay drill"


async def _patch(api: Api, h: dict[str, str], values: dict[str, Any], **body: Any):  # type: ignore[no-untyped-def]
    return await api.client.patch(
        "/api/settings", json={"values": values, "reason": REASON} | body, headers=h
    )


async def _snapshots(redis: Any) -> list[DetectionSettings]:
    """Every mav:settings entry, validated against the JSON Schema and the model."""
    out = []
    for _, fields in await redis.xrange(streams.SETTINGS):
        raw = fields[b"data"] if b"data" in fields else fields["data"]
        validate("detection_settings", json.loads(raw))
        out.append(streams.decode_entry(DetectionSettings, fields))
    return out


async def _stored(pg: asyncpg.Connection) -> dict[str, Any]:
    return {r["key"]: json.loads(r["value"]) for r in await pg.fetch("SELECT * FROM settings")}


# ── read ─────────────────────────────────────────────────────────────────────────────────────────
async def test_everyone_reads_every_setting_with_its_bounds(
    api: Api, analyst_h: dict[str, str]
) -> None:
    r = await api.client.get("/api/settings", headers=analyst_h)
    assert r.status_code == 200
    items = {s["key"]: s for s in r.json()}
    assert set(items) == set(reg.REGISTRY)
    replay = items["detection.threshold.replay"]
    assert replay["value"] is None  # not set: the model bundle decides
    assert replay["schema"] == {
        "kind": "threshold",
        "nullable": True,
        "minimum": 0.01,
        "maximum": 1.0,
        "default": None,
        "consumer": "ml",
    }
    assert items["approvals.four_eyes"]["value"] is True
    assert items["approvals.ttl_min"]["schema"]["kind"] == "int"
    assert items["blocks.ttl_min"]["value"] == 60
    assert all(s["description"] for s in items.values())


# ── change ───────────────────────────────────────────────────────────────────────────────────────
async def test_detection_change_is_audited_per_key_and_published_to_ml(
    api: Api, admin_h: dict[str, str], users: Users, pg: asyncpg.Connection, redis: Any
) -> None:
    api.state.redis = redis
    r = await _patch(
        api,
        admin_h,
        {"detection.threshold.replay": 0.8, "detection.rules.sysid_two_endpoints": False},
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["published"] is True
    assert api.state.settings_dirty is False
    assert sorted((c["key"], c["old"], c["new"]) for c in out["changed"]) == [
        ("detection.rules.sysid_two_endpoints", True, False),
        ("detection.threshold.replay", None, 0.8),
    ]
    after = {s["key"]: s for s in out["settings"]}
    assert after["detection.threshold.replay"]["value"] == 0.8
    assert after["detection.threshold.replay"]["updated_by"] == users.admin_email
    assert after["detection.threshold.replay"]["updated_at"] == T0

    rows = await audit_rows(pg, "settings.change")
    assert {(a["target_id"], a["data"]["from"], a["data"]["to"]) for a in rows} == {
        ("detection.threshold.replay", None, 0.8),
        ("detection.rules.sysid_two_endpoints", True, False),
    }
    assert {(a["actor"], a["reason"], a["target_type"]) for a in rows} == {
        (users.admin_email, REASON, "setting")
    }

    (snap,) = await _snapshots(redis)
    assert snap.ts == T0
    assert snap.attack_thresholds.replay == 0.8
    assert snap.attack_thresholds.command_injection is None
    assert snap.rules.sysid_two_endpoints is False
    assert snap.rules.unknown_sysid_command is True
    assert snap.xgb_threshold is None  # a full snapshot: unset keys are null, not missing


async def test_null_clears_a_threshold_back_to_the_model_default(
    api: Api, admin_h: dict[str, str], pg: asyncpg.Connection, redis: Any
) -> None:
    api.state.redis = redis
    assert (await _patch(api, admin_h, {"detection.xgb_threshold": 0.7})).status_code == 200
    r = await _patch(api, admin_h, {"detection.xgb_threshold": None})
    assert r.status_code == 200
    assert r.json()["changed"] == [{"key": "detection.xgb_threshold", "old": 0.7, "new": None}]
    assert [s.xgb_threshold for s in await _snapshots(redis)] == [0.7, None]
    assert (await _stored(pg))["detection.xgb_threshold"] is None


async def test_numbers_are_normalised_to_the_setting_type(
    api: Api, admin_h: dict[str, str], pg: asyncpg.Connection, redis: Any
) -> None:
    api.state.redis = redis
    r = await _patch(api, admin_h, {"detection.threshold.flooding": 1, "agent.max_steps": 8.0})
    assert r.status_code == 200, r.text
    stored = await _stored(pg)
    assert stored["detection.threshold.flooding"] == 1.0
    assert isinstance(stored["agent.max_steps"], int)
    assert stored["agent.max_steps"] == 8


async def test_an_unchanged_value_writes_nothing(
    api: Api, admin_h: dict[str, str], pg: asyncpg.Connection, redis: Any
) -> None:
    api.state.redis = redis
    api.state.settings_dirty = False
    r = await _patch(api, admin_h, {"approvals.four_eyes": True, "detection.xgb_threshold": None})
    assert r.status_code == 200
    assert r.json()["changed"] == []
    assert r.json()["published"] is False
    assert await audit_rows(pg, "settings.change") == []
    assert await redis.xlen(streams.SETTINGS) == 0


async def test_non_detection_settings_apply_without_a_snapshot(
    api: Api, admin_h: dict[str, str], redis: Any
) -> None:
    """Agent limits are read per run: the next run uses them, ML is not bothered."""
    api.state.redis = redis
    api.state.settings_dirty = False
    r = await _patch(api, admin_h, {"agent.max_steps": 3, "agent.token_budget": 5000})
    assert r.status_code == 200
    assert r.json()["published"] is False
    assert await redis.xlen(streams.SETTINGS) == 0
    limits = await api.state.agent.store.limits(12, 60_000)
    assert (limits.max_steps, limits.token_budget) == (3, 5000)


# ── refusals ─────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("values", "bad_key", "msg"),
    [
        ({"detection.nope": 0.5}, "detection.nope", "unknown setting"),
        ({"detection.threshold.replay": 1.5}, "detection.threshold.replay", "at most 1"),
        ({"detection.threshold.replay": 0}, "detection.threshold.replay", "at least 0.01"),
        ({"detection.xgb_threshold": "0.9"}, "detection.xgb_threshold", "must be a number"),
        ({"detection.xgb_threshold": True}, "detection.xgb_threshold", "must be a number"),
        ({"detection.rules.unknown_sysid_command": 0}, "detection.rules.unknown_sysid_command",
         "true or false"),
        ({"approvals.ttl_min": 3.5}, "approvals.ttl_min", "whole number"),
        ({"approvals.ttl_min": None}, "approvals.ttl_min", "cannot be null"),
        ({"blocks.ttl_min": 0}, "blocks.ttl_min", "at least 1"),
    ],
)  # fmt: skip
async def test_invalid_values_are_refused_and_nothing_changes(
    api: Api,
    admin_h: dict[str, str],
    pg: asyncpg.Connection,
    values: dict[str, Any],
    bad_key: str,
    msg: str,
) -> None:
    before = await _stored(pg)
    # a valid change alongside the invalid one: all or none
    r = await _patch(api, admin_h, {"agent.max_steps": 5, **values})
    assert r.status_code == 422, r.text
    (err,) = r.json()["detail"]
    assert err["loc"] == ["body", "values", bad_key]
    assert msg in err["msg"]
    assert await _stored(pg) == before
    assert await audit_rows(pg, "settings.change") == []


@pytest.mark.parametrize(
    "body",
    [
        {"values": {"agent.max_steps": 5}},  # no reason
        {"values": {"agent.max_steps": 5}, "reason": "  "},  # blank reason
        {"values": {}, "reason": REASON},  # nothing to change
        {"values": {"agent.max_steps": 5}, "reason": REASON, "updated_by": "someone"},  # extra
    ],
)
async def test_a_reason_and_a_well_formed_body_are_mandatory(
    api: Api, admin_h: dict[str, str], pg: asyncpg.Connection, body: dict[str, Any]
) -> None:
    before = await _stored(pg)
    r = await api.client.patch("/api/settings", json=body, headers=admin_h)
    assert r.status_code == 422
    assert await _stored(pg) == before


async def test_analysts_cannot_change_settings(
    api: Api, analyst_h: dict[str, str], pg: asyncpg.Connection
) -> None:
    before = await _stored(pg)
    r = await _patch(api, analyst_h, {"approvals.four_eyes": False})
    assert r.status_code == 403
    assert await _stored(pg) == before


# ── delivery ─────────────────────────────────────────────────────────────────────────────────────
async def test_redis_down_keeps_the_change_and_the_sweep_publishes_it_later(
    api: Api, admin_h: dict[str, str], pg: asyncpg.Connection, redis: Any
) -> None:
    api.state.redis = DownRedis()
    r = await _patch(api, admin_h, {"detection.threshold.gps_tampering": 0.6})
    assert r.status_code == 200
    assert r.json()["published"] is False
    assert (await _stored(pg))["detection.threshold.gps_tampering"] == 0.6  # the decision stands
    assert api.state.settings_dirty is True
    assert (await sweep_once(api.state)).settings_published is False  # still down
    api.state.redis = redis
    assert (await sweep_once(api.state)).settings_published is True
    (snap,) = await _snapshots(redis)
    assert snap.attack_thresholds.gps_tampering == 0.6


async def test_concurrent_changes_end_with_a_snapshot_holding_both(
    api: Api,
    admin_h: dict[str, str],
    admin2_h: dict[str, str],
    pg: asyncpg.Connection,
    redis: Any,
) -> None:
    """Two admins save at the same moment: whatever the interleaving, the newest snapshot - the
    one the ML service keeps - reflects both committed changes."""
    api.state.redis = redis
    for _ in range(5):
        a, b = await asyncio.gather(
            _patch(api, admin_h, {"detection.threshold.replay": 0.81}),
            _patch(api, admin2_h, {"detection.threshold.flooding": 0.91}),
        )
        assert (a.status_code, b.status_code) == (200, 200)
        latest = (await _snapshots(redis))[-1]
        assert latest.attack_thresholds.replay == 0.81
        assert latest.attack_thresholds.flooding == 0.91
        # reset for the next round
        r = await _patch(
            api,
            admin_h,
            {"detection.threshold.replay": None, "detection.threshold.flooding": None},
        )
        assert r.status_code == 200
