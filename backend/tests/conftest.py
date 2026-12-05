"""Test harness: a real PostgreSQL (+ pgvector, + TimescaleDB when available) and a real Redis.

Database, in order of preference:
1. ``TEST_DATABASE_URL`` — a server URL (``postgresql+asyncpg://user@host:port/postgres``); a fresh
   database is created per test session and dropped at the end. Without TimescaleDB on that server
   the migration runs with ``DB_TIMESCALE=optional`` (plain table + view; Timescale tests skip).
2. testcontainers with ``timescale/timescaledb-ha:pg16`` when Docker is available (CI).
3. Otherwise every database test is skipped with the reason.

Redis: a private ``redis-server`` on a free port (skipped when the binary is missing). Tests never
need PX4, the network or an LLM.
"""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import json
import os
import secrets
import shutil
import socket
import subprocess
import threading
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

import asyncpg
import httpx
import pytest
import uvicorn
from redis.asyncio import Redis

from agent.config import AgentConfig
from app.config import BackendConfig, TimescaleMode
from app.db import migrate
from app.main import create_app
from app.security import hash_password
from dronenet_common import MavMessage

TABLES = (
    "refresh_tokens",
    "sessions",
    "agent_runs",
    "reports",
    "agent_steps",
    "controls",
    "blocks",
    "approvals",
    "incidents",
    "alerts",
    "messages",
    "drones",
    "users",
)
MINI = Path(__file__).resolve().parents[2] / "fixtures" / "synth_mini"
PASSWORD = "correct horse battery staple"  # noqa: S105 - test users only
SECRET = "test-secret-" + "x" * 40
T0 = 1_796_400_000.0  # 2026-12-04T15:20:00Z
NO_RATE_LIMITS: dict[str, int] = {
    "rate_limit_login_per_min": 0,
    "rate_limit_login_account_per_min": 0,
    "rate_limit_refresh_per_min": 0,
    "rate_limit_chat_per_min": 0,
    "rate_limit_approvals_per_min": 0,
    "rate_limit_settings_per_min": 0,
}


# ── PostgreSQL ──────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class TestDb:
    __test__ = False  # not a test class (pytest collects Test* names)

    url: str  # postgresql+asyncpg://.../<db>
    timescale: bool

    @property
    def dsn(self) -> str:
        return self.url.replace("postgresql+asyncpg://", "postgresql://", 1)


def _with_db(url: str, name: str) -> str:
    p = urlparse(url)
    return urlunparse(p._replace(path=f"/{name}"))


async def _admin(dsn: str, sql: str) -> Any:
    conn = await asyncpg.connect(dsn)
    try:
        return await conn.fetch(sql)
    finally:
        await conn.close()


def _docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "info"], capture_output=True, check=False).returncode == 0


@pytest.fixture(scope="session")
def server_url() -> Iterator[str]:
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        yield url
        return
    if not _docker_available():
        pytest.skip("no TEST_DATABASE_URL and no Docker for testcontainers")
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer(
        "timescale/timescaledb-ha:pg16",
        username="postgres",
        password="postgres",  # noqa: S106 - throwaway test container
        dbname="postgres",
    ) as pg:
        yield pg.get_connection_url(driver="asyncpg")


@pytest.fixture(scope="session")
def test_db(server_url: str) -> Iterator[TestDb]:
    admin_dsn = server_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    name = f"sentinel_test_{secrets.token_hex(4)}"
    asyncio.run(_admin(admin_dsn, f'CREATE DATABASE "{name}"'))
    url = _with_db(server_url, name)
    rows = asyncio.run(
        _admin(admin_dsn, "SELECT 1 FROM pg_available_extensions WHERE name = 'timescaledb'")
    )
    timescale = bool(rows)
    migrate.upgrade(url, timescale=TimescaleMode.REQUIRED if timescale else TimescaleMode.OPTIONAL)
    try:
        yield TestDb(url, timescale)
    finally:
        asyncio.run(_admin(admin_dsn, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


def _default_settings() -> tuple[tuple[str, Any, str], ...]:
    """The settings rows the migrations seed (0001 + 0003 + 0004 + 0005)."""
    import importlib

    versions = "app.migrations.versions."
    return (
        *importlib.import_module(versions + "0001_initial").DEFAULT_SETTINGS,
        *importlib.import_module(versions + "0003_blocks_and_settings").NEW_SETTINGS,
        *importlib.import_module(versions + "0004_telemetry_physics_rule").NEW_SETTINGS,
        *importlib.import_module(versions + "0005_replayed_command_rule").NEW_SETTINGS,
    )


@pytest.fixture
async def db_clean(test_db: TestDb) -> TestDb:
    """Empty every table (the audit log too: superuser bypasses its append-only trigger here)."""
    conn = await asyncpg.connect(test_db.dsn)
    try:
        await conn.execute("ALTER TABLE audit_log DISABLE TRIGGER USER")
        await conn.execute(f"TRUNCATE {', '.join(TABLES)}, audit_log RESTART IDENTITY CASCADE")
        await conn.execute("ALTER TABLE audit_log ENABLE TRIGGER USER")
        # Settings are seeded by the migration, not truncated: put the defaults back, so a test
        # that changes one (e.g. agent.max_steps) cannot leak into the next.
        await conn.execute("DELETE FROM settings")
        await conn.executemany(
            "INSERT INTO settings (key, value, description) VALUES ($1, $2::jsonb, $3)",
            [(k, json.dumps(v), d) for k, v, d in _default_settings()],
        )
    finally:
        await conn.close()
    return test_db


@pytest.fixture
async def pg(db_clean: TestDb) -> AsyncIterator[asyncpg.Connection]:
    """A raw connection for assertions and fixtures that bypass the API."""
    conn = await asyncpg.connect(db_clean.dsn)
    try:
        yield conn
    finally:
        await conn.close()


# ── Redis ───────────────────────────────────────────────────────────────────────
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="session")
def redis_url() -> Iterator[str]:
    if shutil.which("redis-server") is None:
        pytest.skip("redis-server not installed")
    port = free_port()
    proc = subprocess.Popen(
        [
            "redis-server",
            "--port",
            str(port),
            "--bind",
            "127.0.0.1",
            "--save",
            "",
            "--appendonly",
            "no",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    try:
        yield f"redis://127.0.0.1:{port}/0"
    finally:
        proc.terminate()
        proc.wait(timeout=10)


@pytest.fixture
async def redis(redis_url: str) -> AsyncIterator[Redis]:
    r = Redis.from_url(redis_url)
    await r.flushdb()
    try:
        yield r
    finally:
        await r.aclose()


# ── App ─────────────────────────────────────────────────────────────────────────
class FakeClock:
    def __init__(self, t: float = T0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def cfg(db_clean: TestDb) -> BackendConfig:
    return BackendConfig(
        database_url=db_clean.url,
        jwt_secret=SECRET,
        consumers_enabled=False,
        ws_enabled=False,
        timescale=TimescaleMode.REQUIRED if db_clean.timescale else TimescaleMode.OPTIONAL,
        # Tests drive the sweep (app.jobs.sweep_once) and enable rate limits where they test them.
        sweep_enabled=False,
        **NO_RATE_LIMITS,
    )


@dataclass
class Api:
    client: httpx.AsyncClient
    app: Any
    clock: FakeClock

    @property
    def state(self) -> Any:
        return self.app.state.sentinel

    async def login(self, email: str, password: str = PASSWORD) -> dict[str, Any]:
        r = await self.client.post("/api/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        return r.json()  # type: ignore[no-any-return]

    async def headers(self, email: str) -> dict[str, str]:
        tokens = await self.login(email)
        return {"Authorization": f"Bearer {tokens['access_token']}"}


# Tests never reach an LLM provider and never start investigations on their own unless asked.
TEST_AGENT_CFG = AgentConfig(provider="none", fallback="none", auto_investigate=False)


async def make_api(cfg: BackendConfig, clock: FakeClock, **kwargs: Any) -> AsyncIterator[Api]:
    kwargs.setdefault("agent_cfg", TEST_AGENT_CFG)
    kwargs.setdefault("agent_llm", None)
    app = create_app(cfg, clock=clock, **kwargs)
    # The configured system (never a block target): 2 drones + GCS, independent of SENSOR_* env.
    from ml.config import MlConfig

    app.state.sentinel.feature_context = MlConfig(drones=2).feature_context()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield Api(client, app, clock)


@pytest.fixture
async def api(cfg: BackendConfig, clock: FakeClock) -> AsyncIterator[Api]:
    async for a in make_api(cfg, clock):
        yield a


async def add_user(
    pg: asyncpg.Connection, email: str, role: str, *, active: bool = True
) -> uuid.UUID:
    uid = uuid.uuid4()
    await pg.execute(
        "INSERT INTO users (id, email, password_hash, role, is_active) VALUES ($1, $2, $3, $4, $5)",
        uid,
        email,
        hash_password(PASSWORD),
        role,
        active,
    )
    return uid


@dataclass(frozen=True)
class Users:
    admin: uuid.UUID
    analyst: uuid.UUID
    admin_email: str = "admin@sentinel.test"
    analyst_email: str = "analyst@sentinel.test"


@pytest.fixture
async def users(pg: asyncpg.Connection) -> Users:
    return Users(
        admin=await add_user(pg, "admin@sentinel.test", "admin"),
        analyst=await add_user(pg, "analyst@sentinel.test", "analyst"),
    )


@pytest.fixture
async def admin_h(api: Api, users: Users) -> dict[str, str]:
    return await api.headers(users.admin_email)


@pytest.fixture
async def analyst_h(api: Api, users: Users) -> dict[str, str]:
    return await api.headers(users.analyst_email)


@pytest.fixture
async def admin2_h(api: Api, users: Users, pg: asyncpg.Connection) -> dict[str, str]:
    """A second admin (four-eyes, concurrent changes)."""
    await add_user(pg, "admin2@sentinel.test", "admin")
    return await api.headers("admin2@sentinel.test")


def with_cfg(cfg: BackendConfig, **changes: Any) -> BackendConfig:
    return replace(cfg, **changes)


@contextlib.asynccontextmanager
async def running_server(app: Any) -> AsyncIterator[str]:
    """Serve ``app`` with uvicorn (real sockets, real WebSocket backpressure) in a thread with its
    own event loop; yields ``host:port``."""
    port = free_port()
    config = uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="warning", ws="websockets", lifespan="on"
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        await asyncio.sleep(0.025)
    assert server.started, "uvicorn did not start"
    try:
        yield f"127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await asyncio.to_thread(thread.join, 15)


# ── The mini dataset (agent tools, integration tests) ───────────────────────────────────────────
@pytest.fixture(scope="session")
def mini_model_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Train and save a small bundle (~3 s) with the same code the ml service uses."""
    pytest.importorskip("ml.train", reason="the ml package is not installed")
    from ml.config import MlConfig, disable_outbound_telemetry

    disable_outbound_telemetry()
    from ml.dataset import build_dataset
    from ml.io import load_labels, load_messages
    from ml.split import run_level_split
    from ml.train import TrainOptions, train

    dataset = build_dataset(
        load_messages(MINI / "messages.jsonl.gz"),
        load_labels(MINI / "labels.jsonl"),
        MlConfig(drones=2).feature_context(),
        source={"kind": "files", "synthetic": True},
    )
    bundle = train(
        dataset,
        run_level_split(dataset.frame),
        TrainOptions(n_estimators=60),
        now=1_764_720_000.0,
    )
    return bundle.save(tmp_path_factory.mktemp("model") / "current")


@pytest.fixture(scope="session")
def mini_entries() -> list[tuple[str, MavMessage]]:
    with gzip.open(MINI / "messages.jsonl.gz", "rt", encoding="utf-8") as f:
        rows = [json.loads(line) for line in f]
    return [(r["id"], MavMessage.model_validate(r["msg"])) for r in rows]
