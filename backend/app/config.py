"""Backend configuration from the environment (see .env.example).

Secrets come only from the environment (CLAUDE.md "Security baseline"). ``from_env`` refuses an
unsafe configuration instead of silently running with it: a placeholder or short ``JWT_SECRET``, or
an access-token lifetime above 15 minutes (NFR-14).
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from os import environ

PLACEHOLDER_SECRETS = frozenset({"", "CHANGE_ME", "changeme", "secret"})
MIN_SECRET_LEN = 32
MAX_ACCESS_TTL_MIN = 15


class TimescaleMode(StrEnum):
    """``required`` (default, production): migrations fail without TimescaleDB. ``optional``
    (tests on a plain PostgreSQL only): plain ``messages`` table and a ``messages_1m`` view."""

    REQUIRED = "required"
    OPTIONAL = "optional"


class ConfigError(ValueError):
    pass


def _bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class BackendConfig:
    database_url: str
    jwt_secret: str
    redis_url: str = "redis://localhost:6379/0"
    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "INFO"
    jwt_access_ttl_min: int = 15
    jwt_refresh_ttl_days: int = 7
    cors_origin: str = "http://localhost:3000"
    # Refresh token cookie for the web UI (ADR-0014): httpOnly, SameSite=Strict, path /api/auth.
    # Secure by default; browsers accept Secure cookies from http://localhost.
    refresh_cookie_secure: bool = True
    approval_ttl_min: int = 15
    block_ttl_min: int = 60
    timescale: TimescaleMode = TimescaleMode.REQUIRED
    messages_retention_days: int = 7
    # Redis consumers that persist the streams (consumer group ``backend``).
    consumers_enabled: bool = True
    consumer_group: str = "backend"
    consumer_name: str = "backend-1"
    consumer_batch: int = 500
    consumer_block_ms: int = 1000
    # WebSocket /ws/live.
    ws_enabled: bool = True
    ws_batch_ms: int = 100
    ws_max_messages_per_batch: int = 1000
    ws_max_backlog: int = 10_000  # alerts + agent steps a slow client may owe before it is closed
    ws_session_check_s: float = 10.0  # how often live sockets re-check their login session
    # MinIO (PCAP downloads via pre-signed URLs only, FR-36).
    minio_endpoint: str = "http://localhost:9000"
    minio_public_endpoint: str = ""  # host the browser reaches; defaults to minio_endpoint
    minio_access_key: str = ""
    minio_secret_key: str = ""
    minio_region: str = "us-east-1"
    minio_bucket_pcaps: str = "pcaps"
    minio_presign_ttl_s: int = 300
    # Agent tool run_anomaly_model: the Phase 3c model bundle.
    ml_model_dir: str = "models/current"
    # Drone Anatomy "Run demo" (ADR-0015): off unless DEMO_MODE=true; admin only; catalogued
    # scenarios only, played by the attack simulator in a child process, one at a time.
    demo_mode: bool = False
    demo_repo_root: str = "."  # the directory holding scenarios/
    demo_python: str = field(default_factory=lambda: sys.executable)
    demo_timeout_s: float = 180.0  # the simulator caps a run at ATTACK_MAX_DURATION_S (120 s)
    demo_redis_url: str = ""  # the simulator's own Redis user (labels); empty = its default
    # Approval sweep: expire approvals/blocks and retry the mav:control outbox (ADR-0008).
    sweep_enabled: bool = True
    sweep_interval_s: float = 5.0
    # Rate limits per minute (NFR-16, app/ratelimit.py); 0 switches one off.
    rate_limit_login_per_min: int = 5
    rate_limit_login_account_per_min: int = 10  # failed logins per e-mail, from any address
    rate_limit_refresh_per_min: int = 30
    rate_limit_chat_per_min: int = 20
    rate_limit_approvals_per_min: int = 30
    rate_limit_settings_per_min: int = 30

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> BackendConfig:
        e = environ if env is None else env

        def get(key: str, default: str = "") -> str:
            return e.get(key, default)

        cfg = cls(
            database_url=get("DATABASE_URL"),
            jwt_secret=get("JWT_SECRET"),
            redis_url=get("REDIS_URL", "redis://localhost:6379/0"),
            host=get("BACKEND_HOST", "127.0.0.1"),
            port=int(get("BACKEND_PORT", "8000")),
            log_level=get("LOG_LEVEL", "INFO"),
            jwt_access_ttl_min=int(get("JWT_ACCESS_TTL_MIN", "15")),
            jwt_refresh_ttl_days=int(get("JWT_REFRESH_TTL_DAYS", "7")),
            cors_origin=get("CORS_ORIGIN", "http://localhost:3000"),
            refresh_cookie_secure=_bool(get("REFRESH_COOKIE_SECURE", "true")),
            approval_ttl_min=int(get("APPROVAL_TTL_MIN", "15")),
            block_ttl_min=int(get("BLOCK_TTL_MIN", "60")),
            timescale=TimescaleMode(get("DB_TIMESCALE", "required").strip().lower()),
            messages_retention_days=int(get("MESSAGES_RETENTION_DAYS", "7")),
            consumers_enabled=_bool(get("BACKEND_CONSUMERS", "true")),
            consumer_name=get("BACKEND_CONSUMER_NAME", "backend-1"),
            ws_enabled=_bool(get("BACKEND_WS", "true")),
            ws_batch_ms=int(get("WS_BATCH_MS", "100")),
            ws_max_messages_per_batch=int(get("WS_MAX_MESSAGES_PER_BATCH", "1000")),
            ws_session_check_s=float(get("WS_SESSION_CHECK_S", "10")),
            minio_endpoint=get("MINIO_ENDPOINT", "http://localhost:9000"),
            minio_public_endpoint=get("MINIO_PUBLIC_ENDPOINT"),
            minio_access_key=get("MINIO_ACCESS_KEY") or get("MINIO_ROOT_USER"),
            minio_secret_key=get("MINIO_SECRET_KEY") or get("MINIO_ROOT_PASSWORD"),
            minio_bucket_pcaps=get("MINIO_BUCKET_PCAPS", "pcaps"),
            minio_presign_ttl_s=int(get("MINIO_PRESIGN_TTL_S", "300")),
            ml_model_dir=get("ML_MODEL_DIR", "models/current"),
            demo_mode=_bool(get("DEMO_MODE", "false")),
            demo_repo_root=get("DEMO_REPO_ROOT", "."),
            demo_python=get("DEMO_PYTHON") or sys.executable,
            demo_timeout_s=float(get("DEMO_TIMEOUT_S", "180")),
            demo_redis_url=get("DEMO_REDIS_URL"),
            sweep_enabled=_bool(get("APPROVAL_SWEEP", "true")),
            sweep_interval_s=float(get("APPROVAL_SWEEP_S", "5")),
            rate_limit_login_per_min=int(get("RATE_LIMIT_LOGIN_PER_MIN", "5")),
            rate_limit_login_account_per_min=int(get("RATE_LIMIT_LOGIN_ACCOUNT_PER_MIN", "10")),
            rate_limit_refresh_per_min=int(get("RATE_LIMIT_REFRESH_PER_MIN", "30")),
            rate_limit_chat_per_min=int(get("RATE_LIMIT_CHAT_PER_MIN", "20")),
            rate_limit_approvals_per_min=int(get("RATE_LIMIT_APPROVALS_PER_MIN", "30")),
            rate_limit_settings_per_min=int(get("RATE_LIMIT_SETTINGS_PER_MIN", "30")),
        )
        cfg.validate()
        return cfg

    def validate(self) -> None:
        if not self.database_url:
            raise ConfigError("DATABASE_URL is not set")
        if self.jwt_secret in PLACEHOLDER_SECRETS or len(self.jwt_secret) < MIN_SECRET_LEN:
            raise ConfigError(
                f"JWT_SECRET must be a random value of at least {MIN_SECRET_LEN} characters "
                '(e.g. python -c "import secrets; print(secrets.token_urlsafe(48))")'
            )
        if not 1 <= self.jwt_access_ttl_min <= MAX_ACCESS_TTL_MIN:
            raise ConfigError(f"JWT_ACCESS_TTL_MIN must be 1..{MAX_ACCESS_TTL_MIN} minutes")
        if self.jwt_refresh_ttl_days < 1:
            raise ConfigError("JWT_REFRESH_TTL_DAYS must be at least 1")
        if not 10 <= self.ws_batch_ms <= 1000:
            raise ConfigError("WS_BATCH_MS must be 10..1000")
        if not 1 <= self.ws_session_check_s <= 300:
            raise ConfigError("WS_SESSION_CHECK_S must be 1..300 seconds")
        if self.minio_presign_ttl_s < 1 or self.minio_presign_ttl_s > 3600:
            raise ConfigError("MINIO_PRESIGN_TTL_S must be 1..3600 seconds (short-lived URLs)")
        if not 0.5 <= self.sweep_interval_s <= 60:
            raise ConfigError("APPROVAL_SWEEP_S must be 0.5..60 seconds")
        if not 10 <= self.demo_timeout_s <= 600:
            raise ConfigError("DEMO_TIMEOUT_S must be 10..600 seconds")
        limits = (
            self.rate_limit_login_per_min,
            self.rate_limit_login_account_per_min,
            self.rate_limit_refresh_per_min,
            self.rate_limit_chat_per_min,
            self.rate_limit_approvals_per_min,
            self.rate_limit_settings_per_min,
        )
        if any(n < 0 for n in limits):
            raise ConfigError("RATE_LIMIT_*_PER_MIN must be >= 0 (0 switches a limit off)")
