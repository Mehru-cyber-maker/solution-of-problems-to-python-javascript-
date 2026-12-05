"""Shared state and FastAPI dependencies: database session, current principal, role checks.

Access control is **deny by default** (NFR-13): every router is built with ``analyst_router`` or
``admin_router`` (``public_router`` only for login/refresh and health), and
``tests/test_permission_matrix.py`` fails when a route is added without a policy.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.config import BackendConfig
from app.db.models import Session as LoginSession
from app.db.models import User
from app.metrics import Metrics
from app.security import AccessClaims, Role, TokenError, decode_access_token


@dataclass
class AppState:
    cfg: BackendConfig
    engine: AsyncEngine
    sessions: async_sessionmaker[AsyncSession]
    metrics: Metrics
    redis: Any | None = None  # redis.asyncio.Redis
    clock: Callable[[], float] = time.time
    pcap_store: Any | None = None
    embedder: Any | None = None
    model_provider: Any | None = None
    hub: Any | None = None
    agent: Any | None = None  # agent.service.AgentService
    # dronenet_common.features.FeatureContext: the configured drones and GCS (app.approvals)
    feature_context: Any | None = None
    limiter: Any | None = None  # app.ratelimit.RateLimiter (created on first use)
    demo: Any | None = None  # app.demo.DemoRunner (created on first use, DEMO_MODE only)
    settings_dirty: bool = True  # a mav:settings snapshot is due (start-up, failed publish)
    background: list[Any] = field(default_factory=list)


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    email: str
    role: Role
    session_id: uuid.UUID

    @property
    def actor(self) -> str:
        return self.email


def get_state(request: Request) -> AppState:
    return request.app.state.sentinel  # type: ignore[no-any-return]


async def get_db(state: Annotated[AppState, Depends(get_state)]) -> AsyncIterator[AsyncSession]:
    async with state.sessions() as db:
        yield db


Db = Annotated[AsyncSession, Depends(get_db)]
State = Annotated[AppState, Depends(get_state)]

_bearer = HTTPBearer(auto_error=False)
UNAUTHORIZED = HTTPException(
    status.HTTP_401_UNAUTHORIZED,
    detail="not authenticated",
    headers={"WWW-Authenticate": "Bearer"},
)


async def principal_from_token(db: AsyncSession, state: AppState, token: str) -> Principal:
    """Validate an access token and check the user and the login session are still live."""
    try:
        claims: AccessClaims = decode_access_token(state.cfg.jwt_secret, token, now=state.clock())
    except TokenError as exc:
        raise UNAUTHORIZED from exc
    row = (
        await db.execute(
            select(User, LoginSession)
            .join(LoginSession, LoginSession.user_id == User.id)
            .where(User.id == claims.user_id, LoginSession.id == claims.session_id)
        )
    ).first()
    if row is None:
        raise UNAUTHORIZED
    user, login = row
    if not user.is_active or login.revoked_at is not None:
        raise UNAUTHORIZED
    # The role comes from the database, not the token: a demoted user loses rights immediately.
    return Principal(user.id, user.email, Role(user.role), login.id)


async def current_principal(
    request: Request,
    db: Db,
    state: State,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    if creds is None or creds.scheme.lower() != "bearer":
        raise UNAUTHORIZED
    principal = await principal_from_token(db, state, creds.credentials)
    request.scope.setdefault("state", {})["user_id"] = str(principal.user_id)
    return principal


def require_roles(*roles: Role) -> Callable[..., Any]:
    allowed = frozenset(roles)

    async def check(principal: Annotated[Principal, Depends(current_principal)]) -> Principal:
        if principal.role not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="insufficient role")
        return principal

    check.roles = allowed  # type: ignore[attr-defined]  # read by the permission-matrix test
    return check


ANY_ROLE = require_roles(Role.ANALYST, Role.ADMIN)
ADMIN_ONLY = require_roles(Role.ADMIN)

CurrentUser = Annotated[Principal, Depends(ANY_ROLE)]
CurrentAdmin = Annotated[Principal, Depends(ADMIN_ONLY)]


def analyst_router(**kwargs: Any) -> APIRouter:
    """Routes any signed-in user (analyst or admin) may call."""
    return APIRouter(dependencies=[Depends(ANY_ROLE)], **kwargs)


def admin_router(**kwargs: Any) -> APIRouter:
    return APIRouter(dependencies=[Depends(ADMIN_ONLY)], **kwargs)


def public_router(**kwargs: Any) -> APIRouter:
    """Only login, token refresh and health/metrics endpoints are public."""
    return APIRouter(**kwargs)


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None
