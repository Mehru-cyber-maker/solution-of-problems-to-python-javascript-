"""The system under test: start, stop and restart its services (two interchangeable drivers).

- :class:`LocalStack` runs every service as a local OS process, configured with the same variables
  compose sets: ``redis-server`` (the compose ACL users from ``scripts/redis_acl.sh``, append-only
  persistence like the ``redisdata`` volume), the backend (``python -m app serve --migrate``) on a
  throw-away database, the sensor proxy (``python -m sensor``) and the ML service
  (``python -m ml serve``). It needs no Docker, so it runs in CI and in cloud containers.
- :class:`ComposeStack` drives ``docker compose`` on the developer machine. It is written
  against the compose file and its ``.env`` but has not run in this repository's CI (no Docker
  daemon there); see ``e2e/README.md``.

Both expose the same small interface, so the phases in :mod:`e2e.phases` do not care which one runs.
Every service connects to Redis as its own ACL user (NFR-18); the harness reads as ``admin``.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit, urlunsplit

from e2e.config import ROOT, E2eConfig, Topology

ACL_SCRIPT = ROOT / "scripts" / "redis_acl.sh"
ACL_USERS = ("admin", "sensor", "ml", "backend", "attacks")
ADMIN_EMAIL = "e2e-admin@example.com"


class Service(StrEnum):
    REDIS = "redis"
    SENSOR = "sensor"
    ML = "ml"
    BACKEND = "backend"


class StackError(RuntimeError):
    pass


class Stack(Protocol):
    topology: Topology
    backend_url: str
    sensor_metrics_url: str
    ml_metrics_url: str
    admin_email: str
    admin_password: str

    def redis_url(self, user: str) -> str: ...
    def database_dsn(self) -> str: ...
    def start(self) -> None: ...
    def stop_service(self, service: Service) -> None: ...
    def start_service(self, service: Service) -> None: ...
    def close(self) -> None: ...
    def describe(self) -> dict[str, str]: ...


# ── helpers ──────────────────────────────────────────────────────────────────────────────────────
LIVE_PASSTHROUGH = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_MODEL",
    "ANTHROPIC_EFFORT",
    "ANTHROPIC_MAX_TOKENS",
    "ANTHROPIC_TIMEOUT_S",
)


def llm_env(cfg: E2eConfig, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The analyst: the offline reference provider, or (``E2E_LLM=live``) the Anthropic API.

    The key is only passed through from the caller's environment, never written anywhere. With no
    fallback configured, an LLM outage degrades to the deterministic report (``monitor``).
    """
    e = os.environ if environ is None else environ
    if cfg.llm != "live":
        return {"LLM_PROVIDER": "reference", "LLM_FALLBACK": "none"}
    if not e.get("ANTHROPIC_API_KEY"):
        raise StackError("E2E_LLM=live needs ANTHROPIC_API_KEY in the environment")
    return {"LLM_PROVIDER": "anthropic", "LLM_FALLBACK": "none"} | {
        k: e[k] for k in LIVE_PASSTHROUGH if e.get(k)
    }


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def http_ok(url: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 - fixed local URLs
            return 200 <= r.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def wait_for(check: object, what: str, timeout: float = 60.0, every: float = 0.2) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():  # type: ignore[operator]
            return
        time.sleep(every)
    raise StackError(f"{what} not ready after {timeout:.0f} s")


def redis_ping(port: int, password: str) -> bool:
    """AUTH admin + PING over a raw socket (no client library state to reset)."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1) as s:
            s.sendall(
                f"AUTH admin {password}\r\nPING\r\n".encode()
                if password
                else b"PING\r\n"  # pragma: no cover - the e2e stack always has ACL users
            )
            data = b""
            while data.count(b"\r\n") < 2:
                chunk = s.recv(256)
                if not chunk:
                    break
                data += chunk
            return b"+PONG" in data
    except OSError:
        return False


def asyncpg_dsn(url: str) -> str:
    """postgresql+asyncpg://... -> postgresql://... (asyncpg's own DSN form)."""
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


def with_database(url: str, name: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{name}", parts.query, parts.fragment))


@dataclass
class Proc:
    name: str
    argv: list[str]
    env: dict[str, str]
    log_path: Path
    popen: subprocess.Popen[bytes] | None = None
    starts: int = 0

    def start(self) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        log = self.log_path.open("ab")
        log.write(f"\n=== start #{self.starts + 1} at {time.time():.3f} ===\n".encode())
        log.flush()
        self.popen = subprocess.Popen(  # noqa: S603 - fixed argv built by this module
            self.argv,
            env=self.env,
            cwd=self.log_path.parent,  # not the repo root: its service folders shadow the packages
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        log.close()
        self.starts += 1

    def alive(self) -> bool:
        return self.popen is not None and self.popen.poll() is None

    def stop(self, timeout: float = 20.0) -> None:
        if not self.alive():
            return
        assert self.popen is not None  # noqa: S101 - checked by alive()
        self.popen.send_signal(signal.SIGTERM)
        try:
            self.popen.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.popen.kill()
            self.popen.wait(timeout=10)

    def tail(self, lines: int = 30) -> str:
        try:
            return "\n".join(self.log_path.read_text(errors="replace").splitlines()[-lines:])
        except OSError:
            return ""


# ── local processes ──────────────────────────────────────────────────────────────────────────────
@dataclass
class LocalStack:
    cfg: E2eConfig
    run_dir: Path
    # Started in this order; the web e2e (e2e.webstack) needs only Redis and the backend.
    services: tuple[Service, ...] = (Service.REDIS, Service.BACKEND, Service.SENSOR, Service.ML)
    topology: Topology = field(init=False)
    passwords: dict[str, str] = field(init=False)
    admin_email: str = ADMIN_EMAIL
    admin_password: str = field(init=False)
    redis_port: int = field(init=False)
    backend_port: int = field(init=False)
    sensor_metrics_port: int = field(init=False)
    ml_metrics_port: int = field(init=False)
    db_name: str = field(init=False)
    procs: dict[Service, Proc] = field(init=False, default_factory=dict)
    _db_created: bool = field(init=False, default=False)

    def __post_init__(self) -> None:
        if not self.cfg.database_url:
            raise StackError(
                "the local stack needs a PostgreSQL server: set E2E_DATABASE_URL (or "
                "TEST_DATABASE_URL), e.g. postgresql+asyncpg://postgres@127.0.0.1:5432/postgres"
            )
        for tool in ("redis-server", "sh", "sha256sum"):
            if shutil.which(tool) is None:
                raise StackError(f"{tool} is not installed")
        self.topology = self.cfg.topology
        self.passwords = {u: secrets.token_urlsafe(24) for u in ACL_USERS}
        self.admin_password = secrets.token_urlsafe(18)
        self.redis_port = free_port()
        self.backend_port = free_port()
        self.sensor_metrics_port = free_port()
        self.ml_metrics_port = free_port()
        self.db_name = f"sentinel_e2e_{secrets.token_hex(4)}"
        self.run_dir.mkdir(parents=True, exist_ok=True)

    # urls
    def redis_url(self, user: str) -> str:
        return f"redis://{user}:{self.passwords[user]}@127.0.0.1:{self.redis_port}/0"

    @property
    def backend_url(self) -> str:
        return f"http://127.0.0.1:{self.backend_port}"

    @property
    def sensor_metrics_url(self) -> str:
        return f"http://127.0.0.1:{self.sensor_metrics_port}"

    @property
    def ml_metrics_url(self) -> str:
        return f"http://127.0.0.1:{self.ml_metrics_port}"

    def database_dsn(self) -> str:
        return asyncpg_dsn(with_database(self.cfg.database_url, self.db_name))

    def describe(self) -> dict[str, str]:
        return {
            "target": "local",
            "redis": f"redis-server (ACL users, AOF) on :{self.redis_port}",
            "database": f"{self.db_name} (throw-away, DB_TIMESCALE=optional)",
            "backend": self.backend_url,
        }

    # environment, as compose sets it
    def service_env(self, service: Service) -> dict[str, str]:
        base = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", "/tmp"),  # noqa: S108 - only when HOME is unset
            "LOG_LEVEL": "INFO",
            "PYTHONUNBUFFERED": "1",
            **self.topology.env(),
        }
        if service is Service.SENSOR:
            return base | {
                "REDIS_URL": self.redis_url("sensor"),
                "SENSOR_PCAP_ENABLED": "false",  # no MinIO in the local stack
                "SENSOR_METRICS_HOST": "127.0.0.1",
                "SENSOR_METRICS_PORT": str(self.sensor_metrics_port),
                "SENSOR_SOCKET_RCVBUF": "4194304",
            }
        if service is Service.ML:
            return base | {
                "REDIS_URL": self.redis_url("ml"),
                "ML_MODEL_DIR": str(self.cfg.model_dir),
                "ML_METRICS_HOST": "127.0.0.1",
                "ML_METRICS_PORT": str(self.ml_metrics_port),
                "ML_SETTINGS_POLL_S": "0.5",
                "MLFLOW_TRACKING_URI": f"sqlite:///{self.run_dir / 'mlflow.db'}",
            }
        if service is Service.BACKEND:
            db_url = with_database(self.cfg.database_url, self.db_name)
            return base | {
                "DATABASE_URL": db_url,
                "REDIS_URL": self.redis_url("backend"),
                "BACKEND_HOST": "127.0.0.1",
                "BACKEND_PORT": str(self.backend_port),
                "JWT_SECRET": secrets.token_urlsafe(48),
                "BOOTSTRAP_ADMIN_EMAIL": self.admin_email,
                "BOOTSTRAP_ADMIN_PASSWORD": self.admin_password,
                "DB_TIMESCALE": "optional",
                "MINIO_ENDPOINT": "http://127.0.0.1:9",  # unused: no PCAPs in the local stack
                "MINIO_ACCESS_KEY": "e2e",
                "MINIO_SECRET_KEY": "e2e-not-a-secret",
                "ML_MODEL_DIR": str(self.cfg.model_dir),
                **llm_env(self.cfg),
                "AGENT_CONCURRENCY": "4",
                "RATE_LIMIT_LOGIN_PER_MIN": "60",
                "APPROVAL_SWEEP_S": "2",
            }
        raise ValueError(service)

    def _argv(self, service: Service) -> list[str]:
        py = sys.executable
        if service is Service.REDIS:
            return [
                "redis-server",
                "--port",
                str(self.redis_port),
                "--bind",
                "127.0.0.1",
                "--dir",
                str(self.run_dir / "redis"),
                "--appendonly",
                "yes",
                "--save",
                "",
                "--aclfile",
                str(self.run_dir / "redis" / "users.acl"),
            ]
        if service is Service.SENSOR:
            return [py, "-m", "sensor"]
        if service is Service.ML:
            return [py, "-m", "ml", "serve"]
        return [py, "-m", "app", "serve", "--migrate"]

    def _ready(self, service: Service) -> bool:
        if service is Service.REDIS:
            return redis_ping(self.redis_port, self.passwords["admin"])
        url = {
            Service.SENSOR: self.sensor_metrics_url,
            Service.ML: self.ml_metrics_url,
            Service.BACKEND: self.backend_url,
        }[service]
        return http_ok(f"{url}/readyz")

    # lifecycle
    def start(self) -> None:
        self._create_database()
        acl_dir = self.run_dir / "redis"
        acl_dir.mkdir(parents=True, exist_ok=True)
        env = {
            "PATH": os.environ.get("PATH", ""),
            "REDIS_ACL_FILE": str(acl_dir / "users.acl"),
            **{f"REDIS_{u.upper()}_PASSWORD": pw for u, pw in self.passwords.items()},
        }
        sh = shutil.which("sh") or "/bin/sh"
        out = subprocess.run(  # noqa: S603 - the repo's own generator
            [sh, str(ACL_SCRIPT)], env=env, capture_output=True, text=True, check=False
        )
        if out.returncode != 0:
            raise StackError(f"redis_acl.sh failed: {out.stderr.strip()}")
        for service in self.services:
            env = os.environ.copy() if service is Service.REDIS else self.service_env(service)
            self.procs[service] = Proc(
                service.value, self._argv(service), env, self.run_dir / f"{service.value}.log"
            )
            self.start_service(service)

    def start_service(self, service: Service) -> None:
        proc = self.procs[service]
        proc.start()
        timeout = 120.0 if service is Service.BACKEND else 60.0
        try:
            wait_for(lambda: self._ready(service) or not proc.alive(), service.value, timeout)
        except StackError as exc:
            raise StackError(f"{exc}\n--- {proc.log_path} ---\n{proc.tail()}") from exc
        if not proc.alive():
            raise StackError(f"{service.value} exited\n--- {proc.log_path} ---\n{proc.tail()}")

    def stop_service(self, service: Service) -> None:
        self.procs[service].stop()

    def close(self) -> None:
        for service in (Service.ML, Service.SENSOR, Service.BACKEND, Service.REDIS):
            if service in self.procs:
                with contextlib.suppress(Exception):
                    self.procs[service].stop()
        if self._db_created and not self.cfg.keep:
            self._drop_database()

    # database
    def _admin(self, sql: str) -> None:
        import asyncio

        import asyncpg

        async def go() -> None:
            conn = await asyncpg.connect(asyncpg_dsn(self.cfg.database_url))
            try:
                await conn.execute(sql)
            finally:
                await conn.close()

        asyncio.run(go())

    def _create_database(self) -> None:
        self._admin(f'CREATE DATABASE "{self.db_name}"')
        self._db_created = True

    def _drop_database(self) -> None:
        with contextlib.suppress(Exception):
            self._admin(f'DROP DATABASE IF EXISTS "{self.db_name}" WITH (FORCE)')


# ── docker compose ───────────────────────────────────────────────────────────────────────────────
def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


@dataclass
class ComposeStack:
    """``docker compose`` on the developer machine. Uses the repo's ``.env`` for passwords."""

    cfg: E2eConfig
    run_dir: Path
    topology: Topology = field(init=False)
    env_values: dict[str, str] = field(init=False)
    admin_email: str = field(init=False)
    admin_password: str = field(init=False)

    def __post_init__(self) -> None:
        if shutil.which("docker") is None:
            raise StackError("docker is not installed; use E2E_TARGET=local")
        self.env_values = read_env_file(ROOT / ".env")
        missing = [
            k
            for k in ("REDIS_ADMIN_PASSWORD", "BOOTSTRAP_ADMIN_EMAIL", "BOOTSTRAP_ADMIN_PASSWORD")
            if not self.env_values.get(k)
        ]
        if missing:
            raise StackError(f".env is missing {', '.join(missing)} (see docs/demo.md)")
        self.topology = self.cfg.topology
        self.admin_email = self.env_values["BOOTSTRAP_ADMIN_EMAIL"]
        self.admin_password = self.env_values["BOOTSTRAP_ADMIN_PASSWORD"]
        self.run_dir.mkdir(parents=True, exist_ok=True)

    def _compose(self, *args: str, check: bool = True) -> None:
        env = os.environ | llm_env(self.cfg)
        cmd = ["docker", "compose", "--profile", "sensor", "--profile", "ml", *args]
        log = (self.run_dir / "compose.log").open("a")
        try:
            subprocess.run(  # noqa: S603 - fixed docker compose argv
                cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, check=check
            )
        finally:
            log.close()

    def redis_url(self, user: str) -> str:
        password = self.env_values.get(f"REDIS_{user.upper()}_PASSWORD", "")
        return f"redis://{user}:{password}@127.0.0.1:{self.env_values.get('REDIS_PORT', '6379')}/0"

    @property
    def backend_url(self) -> str:
        return f"http://127.0.0.1:{self.env_values.get('BACKEND_PORT', '8000')}"

    @property
    def sensor_metrics_url(self) -> str:
        return f"http://127.0.0.1:{self.env_values.get('SENSOR_METRICS_PORT', '9101')}"

    @property
    def ml_metrics_url(self) -> str:
        return f"http://127.0.0.1:{self.env_values.get('ML_METRICS_PORT', '9102')}"

    def database_dsn(self) -> str:
        v = self.env_values
        user, db = v.get("POSTGRES_USER", "sentinel"), v.get("POSTGRES_DB", "sentinel")
        port = v.get("POSTGRES_PORT", "5432")
        return f"postgresql://{user}:{v.get('POSTGRES_PASSWORD', '')}@127.0.0.1:{port}/{db}"

    def describe(self) -> dict[str, str]:
        return {"target": "compose", "backend": self.backend_url}

    def start(self) -> None:
        self._compose("up", "-d", "--wait")
        self._wait_all()

    def _wait_all(self) -> None:
        wait_for(lambda: http_ok(f"{self.backend_url}/readyz"), "backend", 180)
        wait_for(lambda: http_ok(f"{self.sensor_metrics_url}/readyz"), "sensor", 60)
        wait_for(lambda: http_ok(f"{self.ml_metrics_url}/readyz"), "ml", 60)

    def stop_service(self, service: Service) -> None:
        self._compose("stop", service.value)

    def start_service(self, service: Service) -> None:
        self._compose("start", service.value)
        if service is Service.REDIS:
            port = int(self.env_values.get("REDIS_PORT", "6379"))
            wait_for(lambda: redis_ping(port, self.env_values["REDIS_ADMIN_PASSWORD"]), "redis")
        else:
            self._wait_all()

    def close(self) -> None:
        """Leaves the stack running (it is the developer's own); only the logs are kept."""
        (self.run_dir / "compose-ps.json").write_text(json.dumps({"left_running": True}))


def make_stack(cfg: E2eConfig, run_dir: Path) -> Stack:
    if cfg.target.value == "compose":
        return ComposeStack(cfg, run_dir)
    return LocalStack(cfg, run_dir)
