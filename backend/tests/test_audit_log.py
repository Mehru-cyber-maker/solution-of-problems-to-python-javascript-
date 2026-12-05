"""NFR (security baseline): ``audit_log`` is append-only, in the database and in the app code."""

from __future__ import annotations

import re
from pathlib import Path

import asyncpg
import pytest

from tests.conftest import Api, Users

APP = Path(__file__).resolve().parents[1] / "app"


@pytest.fixture
async def one_row(api: Api, users: Users, pg: asyncpg.Connection) -> int:
    await api.login(users.analyst_email)
    rid = await pg.fetchval("SELECT max(id) FROM audit_log WHERE action = 'auth.login'")
    assert rid is not None
    return int(rid)


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE audit_log SET reason = 'rewritten' WHERE id = $1",
        "DELETE FROM audit_log WHERE id = $1",
    ],
    ids=["update", "delete"],
)
async def test_rows_cannot_be_changed_or_deleted(
    one_row: int, pg: asyncpg.Connection, sql: str
) -> None:
    with pytest.raises(asyncpg.InsufficientPrivilegeError, match="append-only"):
        await pg.execute(sql, one_row)
    assert await pg.fetchval("SELECT reason FROM audit_log WHERE id = $1", one_row) is None


async def test_the_table_cannot_be_truncated(one_row: int, pg: asyncpg.Connection) -> None:
    with pytest.raises(asyncpg.InsufficientPrivilegeError, match="append-only"):
        await pg.execute("TRUNCATE audit_log")
    assert await pg.fetchval("SELECT count(*) FROM audit_log") >= 1


async def test_logins_failures_and_logouts_are_recorded_with_actor_and_ip(
    api: Api, users: Users, pg: asyncpg.Connection
) -> None:
    bad = await api.client.post(
        "/api/auth/login", json={"email": users.analyst_email, "password": "wrong password!"}
    )
    assert bad.status_code == 401
    tokens = await api.login(users.analyst_email)
    await api.client.post(
        "/api/auth/logout", headers={"Authorization": f"Bearer {tokens['access_token']}"}
    )
    rows = await pg.fetch("SELECT action, actor, ip FROM audit_log ORDER BY id")
    assert [r["action"] for r in rows] == ["auth.login_failed", "auth.login", "auth.logout"]
    assert all(r["actor"] == users.analyst_email for r in rows)
    assert all(r["ip"] for r in rows)


def test_app_code_never_updates_or_deletes_audit_rows() -> None:
    pattern = re.compile(
        r"(update|delete)\(\s*AuditLog|UPDATE\s+audit_log|DELETE\s+FROM\s+audit_log", re.I
    )
    offenders = [
        str(p.relative_to(APP))
        for p in APP.rglob("*.py")
        if "migrations" not in p.parts and pattern.search(p.read_text(encoding="utf-8"))
    ]
    assert offenders == []
