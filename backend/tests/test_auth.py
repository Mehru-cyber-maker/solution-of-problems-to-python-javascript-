"""FR-27 / NFR-14: argon2id hashes, access JWT ≤ 15 min, refresh rotation, reuse revocation, logout,
deactivation, secrets from configuration only."""

from __future__ import annotations

import base64
import json

import httpx
import jwt
import pytest

from app.config import BackendConfig, ConfigError
from app.security import (
    Role,
    TokenError,
    decode_access_token,
    hash_password,
    issue_access_token,
    verify_password,
)
from tests.conftest import PASSWORD, SECRET, T0, Api, Users


def _claims(token: str) -> dict[str, object]:
    opts = {"verify_exp": False, "verify_iat": False}  # tokens carry the fake clock's times
    return jwt.decode(token, SECRET, algorithms=["HS256"], options=opts)


# ── unit ────────────────────────────────────────────────────────────────────────
def test_passwords_are_argon2id_and_verify() -> None:
    h = hash_password("a long enough password")
    assert h.startswith("$argon2id$")
    assert verify_password(h, "a long enough password")
    assert not verify_password(h, "a long enough passworD")
    assert not verify_password(None, "anything at all")  # unknown user: still one verification


def test_short_passwords_are_refused() -> None:
    with pytest.raises(ValueError, match="at least 12"):
        hash_password("short")


def test_access_token_rejects_tampering_none_alg_and_refresh_type() -> None:
    import uuid

    token, _ = issue_access_token(SECRET, uuid.uuid4(), Role.ANALYST, uuid.uuid4(), 900, now=T0)
    assert decode_access_token(SECRET, token, now=T0 + 1).role is Role.ANALYST
    with pytest.raises(TokenError):
        decode_access_token("another-secret-" + "y" * 40, token, now=T0)
    _header, payload, _sig = token.split(".")
    forged_payload = json.loads(base64.urlsafe_b64decode(payload + "=="))
    forged_payload["role"] = "admin"
    forged = ".".join(
        [
            base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode())
            .decode()
            .rstrip("="),
            base64.urlsafe_b64encode(json.dumps(forged_payload).encode()).decode().rstrip("="),
            "",
        ]
    )
    with pytest.raises(TokenError):
        decode_access_token(SECRET, forged, now=T0)
    with pytest.raises(TokenError, match="expired"):
        decode_access_token(SECRET, token, now=T0 + 900)


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"JWT_SECRET": "CHANGE_ME"}, "JWT_SECRET"),
        ({"JWT_SECRET": "short"}, "JWT_SECRET"),
        ({"JWT_ACCESS_TTL_MIN": "30"}, "JWT_ACCESS_TTL_MIN"),
        ({"DATABASE_URL": ""}, "DATABASE_URL"),
    ],
)
def test_config_refuses_unsafe_settings(changes: dict[str, str], match: str) -> None:
    env = {"DATABASE_URL": "postgresql+asyncpg://u@h/db", "JWT_SECRET": SECRET} | changes
    with pytest.raises(ConfigError, match=match):
        BackendConfig.from_env(env)


# ── API ─────────────────────────────────────────────────────────────────────────
async def test_login_returns_short_lived_access_and_refresh_tokens(api: Api, users: Users) -> None:
    tokens = await api.login(users.analyst_email)
    claims = _claims(tokens["access_token"])
    assert claims["exp"] - claims["iat"] == 15 * 60 == tokens["expires_in"]
    assert claims["role"] == "analyst"
    assert claims["typ"] == "access"
    assert tokens["user"]["email"] == users.analyst_email
    me = await api.client.get(
        "/api/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}
    )
    assert me.status_code == 200
    assert me.json()["role"] == "analyst"


async def test_email_is_case_insensitive(api: Api, users: Users) -> None:
    r = await api.client.post(
        "/api/auth/login", json={"email": "  Analyst@Sentinel.TEST ", "password": PASSWORD}
    )
    assert r.status_code == 200


async def test_bad_password_unknown_user_and_inactive_user_get_the_same_401(
    api: Api, users: Users, pg
) -> None:  # type: ignore[no-untyped-def]
    from tests.conftest import add_user

    await add_user(pg, "gone@sentinel.test", "analyst", active=False)
    for email, password in [
        (users.analyst_email, "wrong password here"),
        ("nobody@sentinel.test", PASSWORD),
        ("gone@sentinel.test", PASSWORD),
    ]:
        r = await api.client.post("/api/auth/login", json={"email": email, "password": password})
        assert r.status_code == 401
        assert r.json() == {"detail": "invalid credentials"}
    rows = await pg.fetch("SELECT actor, action FROM audit_log ORDER BY id")
    assert [r["action"] for r in rows] == ["auth.login_failed"] * 3


async def test_access_token_expires_after_15_minutes(api: Api, users: Users) -> None:
    h = await api.headers(users.analyst_email)
    api.clock.advance(15 * 60 - 1)
    assert (await api.client.get("/api/auth/me", headers=h)).status_code == 200
    api.clock.advance(1)
    r = await api.client.get("/api/auth/me", headers=h)
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"


async def test_refresh_rotates_and_reuse_revokes_the_session(api: Api, users: Users, pg) -> None:  # type: ignore[no-untyped-def]
    first = await api.login(users.analyst_email)
    r = await api.client.post("/api/auth/refresh", json={"refresh_token": first["refresh_token"]})
    assert r.status_code == 200
    second = r.json()
    assert second["refresh_token"] != first["refresh_token"]
    h2 = {"Authorization": f"Bearer {second['access_token']}"}
    assert (await api.client.get("/api/auth/me", headers=h2)).status_code == 200

    # The first refresh token was rotated: presenting it again is reuse (stolen copy).
    r = await api.client.post("/api/auth/refresh", json={"refresh_token": first["refresh_token"]})
    assert r.status_code == 401
    # ... which revokes the whole session: the newest tokens stop working too.
    assert (await api.client.get("/api/auth/me", headers=h2)).status_code == 401
    r = await api.client.post("/api/auth/refresh", json={"refresh_token": second["refresh_token"]})
    assert r.status_code == 401
    actions = [row["action"] for row in await pg.fetch("SELECT action FROM audit_log ORDER BY id")]
    assert actions == ["auth.login", "auth.refresh_reuse"]
    reason = await pg.fetchval("SELECT revoked_reason FROM sessions")
    assert reason == "refresh_reuse"


async def test_refresh_token_expires(api: Api, users: Users) -> None:
    tokens = await api.login(users.analyst_email)
    api.clock.advance(7 * 24 * 3600)
    r = await api.client.post("/api/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert r.status_code == 401


async def test_only_the_token_hash_is_stored(api: Api, users: Users, pg) -> None:  # type: ignore[no-untyped-def]
    tokens = await api.login(users.analyst_email)
    stored = await pg.fetchval("SELECT token_hash FROM refresh_tokens")
    assert stored != tokens["refresh_token"]
    assert len(stored) == 64


async def test_logout_revokes_the_access_token_immediately(api: Api, users: Users) -> None:
    tokens = await api.login(users.analyst_email)
    h = {"Authorization": f"Bearer {tokens['access_token']}"}
    assert (await api.client.post("/api/auth/logout", headers=h)).status_code == 204
    assert (await api.client.get("/api/auth/me", headers=h)).status_code == 401
    r = await api.client.post("/api/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert r.status_code == 401


async def test_role_and_activation_come_from_the_database(api: Api, users: Users, pg) -> None:  # type: ignore[no-untyped-def]
    analyst = await api.headers(users.analyst_email)
    assert (await api.client.get("/api/auth/me", headers=analyst)).status_code == 200
    await pg.execute("UPDATE users SET is_active = false WHERE id = $1", users.analyst)
    assert (await api.client.get("/api/auth/me", headers=analyst)).status_code == 401


async def test_admin_user_changes_end_existing_sessions(api: Api, users: Users, pg) -> None:  # type: ignore[no-untyped-def]
    admin = await api.headers(users.admin_email)
    analyst = await api.headers(users.analyst_email)
    r = await api.client.patch(
        f"/api/users/{users.analyst}",
        headers=admin,
        json={"role": "admin", "reason": "promoted for the demo"},
    )
    assert r.status_code == 200
    assert r.json()["role"] == "admin"
    assert (await api.client.get("/api/auth/me", headers=analyst)).status_code == 401
    row = await pg.fetchrow("SELECT action, reason, data FROM audit_log WHERE action='user.update'")
    assert row["reason"] == "promoted for the demo"
    assert json.loads(row["data"]) == {"role": ["analyst", "admin"]}


async def test_admin_cannot_lock_themselves_out(api: Api, users: Users) -> None:
    admin = await api.headers(users.admin_email)
    r = await api.client.patch(
        f"/api/users/{users.admin}", headers=admin, json={"is_active": False, "reason": "oops"}
    )
    assert r.status_code == 409


async def test_create_user_hashes_and_audits(api: Api, users: Users, pg) -> None:  # type: ignore[no-untyped-def]
    admin = await api.headers(users.admin_email)
    r = await api.client.post(
        "/api/users",
        headers=admin,
        json={"email": "New@Sentinel.test", "password": "another long password", "role": "analyst"},
    )
    assert r.status_code == 201
    assert r.json()["email"] == "new@sentinel.test"
    stored = await pg.fetchval("SELECT password_hash FROM users WHERE email='new@sentinel.test'")
    assert stored.startswith("$argon2id$")
    dup = await api.client.post(
        "/api/users",
        headers=admin,
        json={"email": "new@sentinel.test", "password": "another long password", "role": "admin"},
    )
    assert dup.status_code == 409
    assert await pg.fetchval("SELECT count(*) FROM audit_log WHERE action='user.create'") == 1


# ── refresh token as an httpOnly cookie (ADR-0014) ──────────────────────────────
def _cookie(r: httpx.Response) -> tuple[str, str]:
    """The Set-Cookie header for the refresh cookie and its value ('' when it is cleared)."""
    headers = [h for h in r.headers.get_list("set-cookie") if h.startswith("sentinel_refresh=")]
    assert len(headers) == 1, r.headers.get_list("set-cookie")
    header = headers[0]
    value = header.split(";", 1)[0].split("=", 1)[1].strip('"')
    return header, value


async def _cookie_login(api: Api, email: str) -> tuple[dict[str, object], str]:
    r = await api.client.post(
        "/api/auth/login", json={"email": email, "password": PASSWORD, "refresh_in_cookie": True}
    )
    assert r.status_code == 200, r.text
    header, value = _cookie(r)
    attrs = {a.strip().lower() for a in header.split(";")[1:]}
    assert {"httponly", "secure", "samesite=strict", "path=/api/auth"} <= attrs
    assert f"max-age={7 * 24 * 3600}" in attrs
    return r.json(), value


async def _cookie_refresh(api: Api, value: str, origin: str | None = None) -> httpx.Response:
    # Sent by hand: the test client's base URL is http, where a cookie jar drops Secure cookies.
    headers = {"Cookie": f"sentinel_refresh={value}"}
    if origin is not None:
        headers["Origin"] = origin
    return await api.client.post("/api/auth/refresh", headers=headers)


async def test_cookie_login_keeps_the_refresh_token_out_of_the_body(api: Api, users: Users) -> None:
    body, value = await _cookie_login(api, users.analyst_email)
    assert body["refresh_token"] is None
    assert len(value) >= 16
    h = {"Authorization": f"Bearer {body['access_token']}"}
    assert (await api.client.get("/api/auth/me", headers=h)).status_code == 200


async def test_cookie_refresh_rotates_and_reuse_revokes(api: Api, users: Users, pg) -> None:  # type: ignore[no-untyped-def]
    _body, first = await _cookie_login(api, users.analyst_email)
    r = await _cookie_refresh(api, first, origin=api.state.cfg.cors_origin)
    assert r.status_code == 200, r.text
    assert r.json()["refresh_token"] is None
    _header, second = _cookie(r)
    assert second not in ("", first)

    # The rotated cookie presented again is reuse: 401, the session is revoked, the cookie cleared.
    r = await _cookie_refresh(api, first)
    assert r.status_code == 401
    header, value = _cookie(r)
    assert value == ""
    assert "max-age=0" in header.lower()
    assert (await _cookie_refresh(api, second)).status_code == 401
    actions = [r["action"] for r in await pg.fetch("SELECT action FROM audit_log ORDER BY id")]
    assert actions == ["auth.login", "auth.refresh_reuse"]


async def test_cookie_refresh_without_a_cookie_or_from_another_origin_is_refused(
    api: Api, users: Users
) -> None:
    r = await api.client.post("/api/auth/refresh")
    assert r.status_code == 401
    assert r.json() == {"detail": "invalid credentials"}
    _body, value = await _cookie_login(api, users.analyst_email)
    r = await _cookie_refresh(api, value, origin="http://evil.example")
    assert r.status_code == 403
    # Refused before the token was used: it still works from the web origin.
    assert (await _cookie_refresh(api, value, origin=api.state.cfg.cors_origin)).status_code == 200


async def test_body_token_wins_over_the_cookie(api: Api, users: Users) -> None:
    tokens = await api.login(users.analyst_email)
    r = await api.client.post(
        "/api/auth/refresh",
        json={"refresh_token": tokens["refresh_token"]},
        headers={"Cookie": "sentinel_refresh=" + "x" * 40},
    )
    assert r.status_code == 200
    assert r.json()["refresh_token"] is not None
    assert "sentinel_refresh=" not in r.headers.get("set-cookie", "")


async def test_logout_clears_the_cookie(api: Api, users: Users) -> None:
    body, value = await _cookie_login(api, users.analyst_email)
    r = await api.client.post(
        "/api/auth/logout", headers={"Authorization": f"Bearer {body['access_token']}"}
    )
    assert r.status_code == 204
    header, cleared = _cookie(r)
    assert cleared == ""
    assert "max-age=0" in header.lower()
    assert (await _cookie_refresh(api, value)).status_code == 401


def test_refresh_cookie_secure_can_be_turned_off_for_plain_http_hosts() -> None:
    env = {"DATABASE_URL": "postgresql+asyncpg://u@h/db", "JWT_SECRET": SECRET}
    assert BackendConfig.from_env(env).refresh_cookie_secure is True
    off = BackendConfig.from_env(env | {"REFRESH_COOKIE_SECURE": "false"})
    assert off.refresh_cookie_secure is False
