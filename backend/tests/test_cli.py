"""``python -m app``: OpenAPI export, first-admin creation and config validation."""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path

import asyncpg
import pytest

from app.__main__ import bootstrap_admin, main, openapi_document
from app.config import BackendConfig
from tests.conftest import PASSWORD, SECRET, TestDb


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, db_clean: TestDb) -> TestDb:
    """An empty database: rows other tests left behind (e.g. approvals decided by an admin) would
    otherwise pin the users these tests delete."""
    test_db = db_clean
    monkeypatch.setenv("DATABASE_URL", test_db.url)
    monkeypatch.setenv("JWT_SECRET", SECRET)
    monkeypatch.setenv("DB_TIMESCALE", "required" if test_db.timescale else "optional")
    return test_db


def _fetch(dsn: str, sql: str, *args: object) -> list[asyncpg.Record]:
    async def run() -> list[asyncpg.Record]:
        conn = await asyncpg.connect(dsn)
        try:
            return list(await conn.fetch(sql, *args))
        finally:
            await conn.close()

    return asyncio.run(run())


def test_openapi_export_needs_no_services(tmp_path: Path) -> None:
    out = tmp_path / "openapi.json"
    assert main(["openapi", "--out", str(out)]) == 0
    doc = json.loads(out.read_text())
    assert doc == json.loads(json.dumps(openapi_document()))
    assert doc["info"]["title"] == "DroneNet Sentinel API"
    assert {"/api/auth/login", "/api/alerts", "/api/messages", "/readyz"} <= set(doc["paths"])
    tags = {t["name"] for t in doc["tags"]}
    used = {t for p in doc["paths"].values() for op in p.values() for t in op.get("tags", [])}
    assert used <= tags  # every operation is tagged with a documented tag


def test_create_user_reads_the_password_from_the_environment(
    env: TestDb, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    email = f"first-admin-{uuid.uuid4().hex[:8]}@sentinel.test"
    monkeypatch.setenv("SENTINEL_NEW_PASSWORD", PASSWORD)
    assert main(["create-user", "--email", email.upper(), "--role", "admin"]) == 0
    user_id = json.loads(capsys.readouterr().out)["user_id"]
    rows = _fetch(
        env.dsn, "SELECT email, role, password_hash FROM users WHERE id = $1", uuid.UUID(user_id)
    )
    assert rows[0]["email"] == email  # normalised to lower case
    assert rows[0]["role"] == "admin"
    assert rows[0]["password_hash"].startswith("$argon2id$")
    audit = _fetch(env.dsn, "SELECT actor FROM audit_log WHERE target_id = $1", user_id)
    assert [a["actor"] for a in audit] == ["cli"]
    # A second user with the same e-mail is refused cleanly.
    assert main(["create-user", "--email", email, "--role", "analyst"]) == 2
    assert "already registered" in capsys.readouterr().err


def test_create_user_refuses_weak_passwords(
    env: TestDb, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SENTINEL_NEW_PASSWORD", "short")
    assert main(["create-user", "--email", "weak@sentinel.test", "--role", "analyst"]) == 2
    assert "password" in capsys.readouterr().err


def test_invalid_configuration_exits_with_code_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://x@localhost/y")
    monkeypatch.setenv("JWT_SECRET", "CHANGE_ME")
    assert main(["migrate"]) == 2
    assert "JWT_SECRET" in capsys.readouterr().err


def test_bootstrap_admin_only_when_there_is_none_and_never_with_a_placeholder(env: TestDb) -> None:
    _fetch(env.dsn, "DELETE FROM users WHERE role = 'admin'")
    cfg = BackendConfig.from_env()
    email = f"boot-{uuid.uuid4().hex[:8]}@sentinel.test"
    assert asyncio.run(bootstrap_admin(cfg, {})) is None  # not configured
    placeholder = {"BOOTSTRAP_ADMIN_EMAIL": email, "BOOTSTRAP_ADMIN_PASSWORD": "CHANGE_ME"}
    assert asyncio.run(bootstrap_admin(cfg, placeholder)) is None
    real = {"BOOTSTRAP_ADMIN_EMAIL": email, "BOOTSTRAP_ADMIN_PASSWORD": PASSWORD}
    created = asyncio.run(bootstrap_admin(cfg, real))
    assert created is not None
    other = {"BOOTSTRAP_ADMIN_EMAIL": "second@sentinel.test", "BOOTSTRAP_ADMIN_PASSWORD": PASSWORD}
    assert asyncio.run(bootstrap_admin(cfg, other)) is None  # an admin exists now
    admins = _fetch(env.dsn, "SELECT email FROM users WHERE role = 'admin'")
    assert [a["email"] for a in admins] == [email]
