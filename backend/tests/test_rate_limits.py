"""NFR-16: auth and chat endpoints (and the state-changing admin endpoints) are rate-limited;
over the limit the API answers 429 with ``Retry-After`` before doing any work."""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from app import ratelimit
from app.config import BackendConfig
from app.ratelimit import RateLimiter
from tests.conftest import NO_RATE_LIMITS, PASSWORD, Api, FakeClock, Users, make_api


# ── the limiter ──────────────────────────────────────────────────────────────────────────────────
def test_allows_n_per_window_then_says_when_to_retry() -> None:
    clock = FakeClock(1000.0)
    rl = RateLimiter(clock)
    for _ in range(3):
        assert rl.hit("login", "10.0.0.1", 3) is None
        clock.advance(10)
    assert rl.hit("login", "10.0.0.1", 3) == pytest.approx(30.0)  # the first hit leaves at +60
    clock.advance(30)
    assert rl.hit("login", "10.0.0.1", 3) is None  # sliding window, not a fixed minute


def test_refused_requests_do_not_extend_the_wait() -> None:
    clock = FakeClock(0.0)
    rl = RateLimiter(clock)
    assert rl.hit("chat", "u", 1) is None
    for _ in range(10):
        clock.advance(5)
        assert rl.hit("chat", "u", 1) is not None
    clock.advance(10)  # 60 s after the only allowed hit
    assert rl.hit("chat", "u", 1) is None


def test_keys_and_limits_are_counted_separately() -> None:
    rl = RateLimiter(FakeClock(0.0))
    assert rl.hit("chat", "alice", 1) is None
    assert rl.hit("chat", "alice", 1) is not None
    assert rl.hit("chat", "bob", 1) is None
    assert rl.hit("settings", "alice", 1) is None


def test_zero_switches_a_limit_off() -> None:
    rl = RateLimiter(FakeClock(0.0))
    assert all(rl.hit("login", "ip", 0) is None for _ in range(1000))


def test_memory_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ratelimit, "MAX_KEYS", 3)
    rl = RateLimiter(FakeClock(0.0))
    for ip in ("a", "b", "c", "d"):
        assert rl.hit("login", ip, 1) is None
    assert len(rl._hits) == 3
    assert rl.hit("login", "a", 1) is None  # the oldest key was forgotten, not "d"
    assert rl.hit("login", "d", 1) is not None


# ── the API ──────────────────────────────────────────────────────────────────────────────────────
async def _api(cfg: BackendConfig, clock: FakeClock, **limits: int) -> AsyncIterator[Api]:
    changes = {k: 0 for k in NO_RATE_LIMITS} | {
        f"rate_limit_{k}_per_min": v for k, v in limits.items()
    }
    async for api in make_api(dataclasses.replace(cfg, **changes), clock):
        yield api


def _metric(text: str, name: str) -> float:
    line = f'backend_rate_limited_total{{limit="{name}"}}'
    for row in text.splitlines():
        if row.startswith(line):
            return float(row.split()[-1])
    return 0.0


@pytest.mark.integration
async def test_login_is_limited_per_client_ip(
    cfg: BackendConfig, clock: FakeClock, users: Users
) -> None:
    async for api in _api(cfg, clock, login=5):
        wrong = {"email": users.admin_email, "password": "not the password at all"}
        for _ in range(5):  # failed attempts count: this is what stops password guessing
            assert (await api.client.post("/api/auth/login", json=wrong)).status_code == 401
        right = {"email": users.admin_email, "password": PASSWORD}
        r = await api.client.post("/api/auth/login", json=right)
        assert r.status_code == 429  # even the right password waits
        assert r.headers["Retry-After"] == "60"
        assert "5 requests per minute" in r.json()["detail"]
        # another client address is unaffected
        other = httpx.ASGITransport(app=api.app, client=("192.0.2.7", 40000))
        async with httpx.AsyncClient(transport=other, base_url="http://test") as c2:
            assert (await c2.post("/api/auth/login", json=right)).status_code == 200
        clock.advance(60)
        assert (await api.client.post("/api/auth/login", json=right)).status_code == 200
        assert _metric((await api.client.get("/metrics")).text, "login") == 1.0


@pytest.mark.integration
async def test_failed_logins_are_limited_per_account_from_any_address(
    cfg: BackendConfig, clock: FakeClock, users: Users
) -> None:
    """Guesses spread over many addresses (each under the per-IP limit) still stop per account."""
    async for api in _api(cfg, clock, login=5, login_account=3):
        wrong = {"email": users.admin_email.upper(), "password": "not the password at all"}
        right = {"email": users.admin_email, "password": PASSWORD}

        async def from_ip(ip: str, body: dict[str, str], app: object = api.app) -> httpx.Response:
            t = httpx.ASGITransport(app=app, client=(ip, 40000))  # type: ignore[arg-type]
            async with httpx.AsyncClient(transport=t, base_url="http://test") as c:
                return await c.post("/api/auth/login", json=body)

        for i in range(3):
            assert (await from_ip(f"192.0.2.{i + 1}", wrong)).status_code == 401
        r = await from_ip("192.0.2.50", right)
        assert r.status_code == 429  # a fresh address, the right password: the account waits
        assert "login_account" in r.json()["detail"]
        # Other accounts are unaffected, and an unknown e-mail is limited the same way (no oracle).
        other = {"email": users.analyst_email, "password": PASSWORD}
        assert (await from_ip("192.0.2.51", other)).status_code == 200
        ghost = {"email": "nobody@sentinel.test", "password": "not the password at all"}
        assert [(await from_ip("192.0.2.60", ghost)).status_code for _ in range(4)] == [
            401,
            401,
            401,
            429,
        ]
        clock.advance(60)
        assert (await from_ip("192.0.2.50", right)).status_code == 200
        assert _metric((await api.client.get("/metrics")).text, "login_account") == 2.0


@pytest.mark.integration
async def test_successful_logins_do_not_count_against_the_account(
    cfg: BackendConfig, clock: FakeClock, users: Users
) -> None:
    async for api in _api(cfg, clock, login_account=2):
        right = {"email": users.admin_email, "password": PASSWORD}
        for _ in range(5):
            assert (await api.client.post("/api/auth/login", json=right)).status_code == 200


@pytest.mark.integration
async def test_refresh_is_limited_per_client_ip(cfg: BackendConfig, clock: FakeClock) -> None:
    async for api in _api(cfg, clock, refresh=2):
        body = {"refresh_token": "x" * 32}
        codes = [
            (await api.client.post("/api/auth/refresh", json=body)).status_code for _ in range(3)
        ]
        assert codes == [401, 401, 429]


@pytest.mark.integration
async def test_chat_and_agent_runs_share_a_per_user_limit(
    cfg: BackendConfig, clock: FakeClock, users: Users
) -> None:
    """The limit is checked before the agent is consulted, so a refused request spends no LLM
    tokens. (The agent is switched off here: allowed requests answer 503.)"""
    async for api in _api(cfg, clock, chat=2):
        api.state.agent = None
        analyst = await api.headers(users.analyst_email)
        admin = await api.headers(users.admin_email)
        chat = {"question": "what happened?"}
        assert (
            await api.client.post("/api/agent/chat", json=chat, headers=analyst)
        ).status_code == 503
        run = {"alert_id": str(uuid.uuid4())}
        assert (
            await api.client.post("/api/agent/runs", json=run, headers=analyst)
        ).status_code == 503
        r = await api.client.post("/api/agent/chat", json=chat, headers=analyst)
        assert r.status_code == 429
        assert 1 <= int(r.headers["Retry-After"]) <= 60
        r = await api.client.post("/api/agent/runs", json=run, headers=analyst)
        assert r.status_code == 429
        # per user: the admin still has their own budget
        assert (
            await api.client.post("/api/agent/chat", json=chat, headers=admin)
        ).status_code == 503


@pytest.mark.integration
async def test_approval_actions_are_limited_per_user(
    cfg: BackendConfig, clock: FakeClock, users: Users
) -> None:
    async for api in _api(cfg, clock, approvals=2):
        h = await api.headers(users.analyst_email)
        body = {"alert_id": str(uuid.uuid4()), "reason": "suspicious sender"}
        codes = [
            (await api.client.post("/api/approvals", json=body, headers=h)).status_code
            for _ in range(3)
        ]
        assert codes == [404, 404, 429]
        admin = await api.headers(users.admin_email)
        ghost = uuid.uuid4()
        for verb in ("approve", "reject"):  # decisions draw from the same per-user budget
            r = await api.client.post(
                f"/api/approvals/{ghost}/{verb}", json={"reason": "checked"}, headers=admin
            )
            assert r.status_code == 404
        r = await api.client.post(
            f"/api/blocks/{ghost}/unblock", json={"reason": "checked"}, headers=admin
        )
        assert r.status_code == 429


@pytest.mark.integration
async def test_settings_changes_are_limited_per_user(
    cfg: BackendConfig, clock: FakeClock, users: Users
) -> None:
    async for api in _api(cfg, clock, settings=1):
        h = await api.headers(users.admin_email)
        body: dict[str, Any] = {"values": {"agent.max_steps": 9}, "reason": "lab tuning"}
        assert (await api.client.patch("/api/settings", json=body, headers=h)).status_code == 200
        r = await api.client.patch("/api/settings", json=body, headers=h)
        assert r.status_code == 429
        assert (await api.client.get("/api/settings", headers=h)).status_code == 200  # reads free


@pytest.mark.integration
async def test_anonymous_requests_are_refused_before_they_count(
    cfg: BackendConfig, clock: FakeClock, users: Users
) -> None:
    """Per-user limits key on the authenticated user: no token is 401, not a shared bucket."""
    async for api in _api(cfg, clock, chat=1):
        for _ in range(3):
            r = await api.client.post("/api/agent/chat", json={"question": "hi"})
            assert r.status_code == 401
