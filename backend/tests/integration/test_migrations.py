"""Phase 4 acceptance: migrations upgrade and downgrade cleanly on a fresh database.

The TimescaleDB checks (hypertable, retention policy, continuous aggregate) are marked ``timescale``
and skip on a server without the extension (CI runs them on ``timescale/timescaledb-ha:pg16``).
"""

from __future__ import annotations

import asyncio
import importlib
import secrets
from collections.abc import Iterator
from typing import Any

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import TimescaleMode
from app.db import migrate
from app.settings_registry import REGISTRY
from tests.conftest import _with_db

pytestmark = pytest.mark.integration

APP_TABLES = {
    "agent_runs",
    "users",
    "sessions",
    "refresh_tokens",
    "drones",
    "messages",
    "alerts",
    "incidents",
    "approvals",
    "blocks",
    "controls",
    "audit_log",
    "agent_steps",
    "reports",
    "settings",
}


def _q(dsn: str, sql: str) -> list[Any]:
    async def run() -> list[Any]:
        conn = await asyncpg.connect(dsn)
        try:
            return list(await conn.fetch(sql))
        finally:
            await conn.close()

    return asyncio.run(run())


def _dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


@pytest.fixture
def fresh(server_url: str) -> Iterator[tuple[str, bool]]:
    """A brand-new empty database: (url, timescale available)."""
    name = f"sentinel_mig_{secrets.token_hex(4)}"
    _q(_dsn(server_url), f'CREATE DATABASE "{name}"')
    has_ts = bool(
        _q(_dsn(server_url), "SELECT 1 FROM pg_available_extensions WHERE name = 'timescaledb'")
    )
    try:
        yield _with_db(server_url, name), has_ts
    finally:
        _q(_dsn(server_url), f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _tables(url: str) -> set[str]:
    rows = _q(_dsn(url), "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    return {r["tablename"] for r in rows}


def _mode(has_ts: bool) -> TimescaleMode:
    return TimescaleMode.REQUIRED if has_ts else TimescaleMode.OPTIONAL


def test_upgrade_downgrade_upgrade_round_trip(fresh: tuple[str, bool]) -> None:
    url, has_ts = fresh
    migrate.upgrade(url, timescale=_mode(has_ts))
    assert _tables(url) == APP_TABLES | {"alembic_version"}
    assert _q(_dsn(url), "SELECT version_num FROM alembic_version")[0][0] == "0004"
    assert _q(_dsn(url), "SELECT 1 FROM pg_views WHERE viewname = 'messages_1m'") or has_ts
    settings = {r["key"] for r in _q(_dsn(url), "SELECT key FROM settings")}
    assert settings == set(REGISTRY)  # every registered setting is seeded, nothing else

    migrate.downgrade(url)
    assert _tables(url) == {"alembic_version"}
    assert not _q(_dsn(url), "SELECT 1 FROM alembic_version")
    assert not _q(_dsn(url), "SELECT 1 FROM pg_proc WHERE proname = 'audit_log_append_only'")
    assert not _q(_dsn(url), "SELECT 1 FROM pg_class WHERE relname = 'messages_1m'")

    migrate.upgrade(url, timescale=_mode(has_ts))  # a downgraded database upgrades again
    assert _tables(url) == APP_TABLES | {"alembic_version"}


def test_schema_guards_exist(fresh: tuple[str, bool]) -> None:
    url, has_ts = fresh
    migrate.upgrade(url, timescale=_mode(has_ts))
    dsn = _dsn(url)
    triggers = {
        r["tgname"] for r in _q(dsn, "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")
    }
    assert {"audit_log_no_update_delete", "audit_log_no_truncate"} <= triggers
    idx = {
        r["indexname"]: r["indexdef"]
        for r in _q(dsn, "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname='public'")
    }
    hnsw = [d for d in idx.values() if "USING hnsw" in d]
    assert hnsw
    assert "vector_cosine_ops" in hnsw[0]
    pending = idx["uq_approvals_pending"]
    for part in ("UNIQUE", "NULLS NOT DISTINCT", "status", "pending"):
        assert part in pending
    auto = idx["uq_agent_runs_auto_alert"]  # one automatic investigation per alert (0002)
    for part in ("UNIQUE", "alert_id", "trigger", "auto"):
        assert part in auto
    active = idx["uq_blocks_active_sender"]  # one active block per sender (0003)
    for part in ("UNIQUE", "src_ip", "src_port", "sys_id", "active"):
        assert part in active
    assert "stream_id IS NULL" in idx["ix_controls_unpublished"]  # the control outbox


def test_0003_downgrades_to_0002_alone(fresh: tuple[str, bool]) -> None:
    url, has_ts = fresh
    migrate.upgrade(url, timescale=_mode(has_ts))
    migrate.downgrade(url, "0002", timescale=_mode(has_ts))
    assert "blocks" not in _tables(url)
    cols = {
        r["column_name"]
        for r in _q(
            _dsn(url),
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'controls'",
        )
    }
    assert not {"block_id", "seq", "published_at"} & cols
    settings = {r["key"] for r in _q(_dsn(url), "SELECT key FROM settings")}
    assert "approvals.four_eyes" not in settings
    assert "approvals.ttl_min" in settings  # 0001's rows stay
    migrate.upgrade(url, timescale=_mode(has_ts))
    assert "blocks" in _tables(url)


def test_0002_downgrades_to_0001_alone(fresh: tuple[str, bool]) -> None:
    url, has_ts = fresh
    migrate.upgrade(url, timescale=_mode(has_ts))
    migrate.downgrade(url, "0001", timescale=_mode(has_ts))
    tables = _tables(url)
    assert "agent_runs" not in tables
    assert "agent_steps" in tables  # 0001 untouched
    migrate.upgrade(url, timescale=_mode(has_ts))
    assert "agent_runs" in _tables(url)


def test_required_mode_fails_without_timescale(fresh: tuple[str, bool]) -> None:
    url, has_ts = fresh
    if has_ts:
        pytest.skip("TimescaleDB is installed on this server")
    with pytest.raises(Exception, match="timescaledb"):
        migrate.upgrade(url, timescale=TimescaleMode.REQUIRED)
    assert "users" not in _tables(url)  # the failed migration left nothing behind


@pytest.mark.timescale
def test_timescale_objects(fresh: tuple[str, bool]) -> None:
    url, has_ts = fresh
    if not has_ts:
        pytest.skip("TimescaleDB not available on this server (CI runs this)")
    migrate.upgrade(url, timescale=TimescaleMode.REQUIRED, retention_days=3)
    dsn = _dsn(url)
    hyper = _q(dsn, "SELECT hypertable_name FROM timescaledb_information.hypertables")
    assert [r[0] for r in hyper] == ["messages"]
    dims = _q(
        dsn,
        "SELECT column_name, time_interval FROM timescaledb_information.dimensions "
        "WHERE hypertable_name = 'messages'",
    )
    assert dims[0]["column_name"] == "ts"
    assert str(dims[0]["time_interval"]) == "1:00:00"
    jobs = {
        r["proc_name"]: r["config"]
        for r in _q(
            dsn, "SELECT proc_name, config::text AS config FROM timescaledb_information.jobs"
        )
    }
    assert "3 days" in jobs["policy_retention"]
    assert "policy_refresh_continuous_aggregate" in jobs
    cagg = _q(
        dsn,
        "SELECT materialized_only FROM timescaledb_information.continuous_aggregates "
        "WHERE view_name = 'messages_1m'",
    )
    assert cagg
    assert cagg[0][0] is False  # real-time aggregation: fresh minutes are visible

    migrate.downgrade(url)
    assert _tables(url) == {"alembic_version"}
    assert not _q(dsn, "SELECT 1 FROM timescaledb_information.continuous_aggregates")


def test_relkind_is_a_str_through_asyncpg(fresh: tuple[str, bool]) -> None:
    """Regression: relkind is PostgreSQL's "char" type, which asyncpg returns as bytes.

    The downgrade compared it with "v", never matched, and dropped the TimescaleDB continuous
    aggregate with DROP VIEW, which TimescaleDB refuses. This test runs on plain PostgreSQL too.
    """
    url, has_ts = fresh
    migrate.upgrade(url, timescale=_mode(has_ts))
    initial = importlib.import_module("app.migrations.versions.0001_initial")

    async def kinds() -> tuple[str | None, str | None, str | None]:
        engine = create_async_engine(url)
        try:
            async with engine.connect() as conn:
                return await conn.run_sync(
                    lambda c: (
                        initial._relkind(c, "messages_1m"),
                        initial._relkind(c, "users"),
                        initial._relkind(c, "no_such_relation"),
                    )
                )
        finally:
            await engine.dispose()

    view, table, missing = asyncio.run(kinds())
    assert (view, table, missing) == ("v", "r", None)
    migrate.downgrade(url)
