"""Login, refresh-token rotation, logout and the current user (FR-27, NFR-14).

Refresh tokens rotate on every use. Presenting an already-used refresh token means it was copied
(stolen or replayed): the whole login session is revoked and the event is audited.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy import select

from app import audit
from app.api.schemas import LoginIn, RefreshIn, TokenOut, UserOut, epoch
from app.db.models import RefreshToken, User
from app.db.models import Session as LoginSession
from app.deps import (
    UNAUTHORIZED,
    AppState,
    CurrentUser,
    Db,
    State,
    analyst_router,
    client_ip,
    public_router,
)
from app.ratelimit import limit
from app.security import (
    Role,
    hash_password,
    hash_refresh_token,
    issue_access_token,
    needs_rehash,
    new_refresh_token,
    verify_password,
)

router = public_router(prefix="/api/auth", tags=["auth"])
private = analyst_router(prefix="/api/auth", tags=["auth"])

INVALID = HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid credentials")


def user_out(u: User) -> UserOut:
    return UserOut(
        id=u.id,
        email=u.email,
        role=u.role,  # type: ignore[arg-type]
        is_active=u.is_active,
        created_at=epoch(u.created_at) or 0.0,
        last_login_at=epoch(u.last_login_at),
    )


def _now(state: AppState) -> datetime:
    return datetime.fromtimestamp(state.clock(), tz=UTC)


async def _issue(
    db: Db, state: AppState, user: User, login: LoginSession, now: datetime
) -> TokenOut:
    cfg = state.cfg
    refresh, refresh_hash = new_refresh_token()
    refresh_ttl = timedelta(days=cfg.jwt_refresh_ttl_days)
    db.add(RefreshToken(session_id=login.id, token_hash=refresh_hash, expires_at=now + refresh_ttl))
    access, _exp = issue_access_token(
        cfg.jwt_secret,
        user.id,
        Role(user.role),
        login.id,
        cfg.jwt_access_ttl_min * 60,
        now=now.timestamp(),
    )
    return TokenOut(
        access_token=access,
        expires_in=cfg.jwt_access_ttl_min * 60,
        refresh_token=refresh,
        refresh_expires_in=int(refresh_ttl.total_seconds()),
        user=user_out(user),
    )


@router.post(
    "/login",
    response_model=TokenOut,
    summary="Log in with e-mail and password (rate-limited per client IP)",
    dependencies=[Depends(limit("login"))],
)
async def login(body: LoginIn, request: Request, db: Db, state: State) -> TokenOut:
    now = _now(state)
    ip = client_ip(request)
    user = (await db.execute(select(User).where(User.email == body.email))).scalar_one_or_none()
    ok = verify_password(user.password_hash if user else None, body.password)
    if not ok or user is None or not user.is_active:
        await audit.record(
            db,
            actor=body.email,
            action="auth.login_failed",
            actor_id=user.id if user else None,
            ip=ip,
            reason="inactive account" if (ok and user is not None) else "bad credentials",
        )
        await db.commit()
        raise INVALID
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
    user.last_login_at = now
    login_session = LoginSession(
        id=uuid.uuid4(),
        user_id=user.id,
        ip=ip,
        user_agent=(request.headers.get("user-agent") or "")[:256] or None,
        created_at=now,
        last_used_at=now,
    )
    db.add(login_session)
    await db.flush()
    out = await _issue(db, state, user, login_session, now)
    await audit.record(
        db,
        actor=user.email,
        actor_id=user.id,
        action="auth.login",
        target_type="session",
        target_id=login_session.id,
        ip=ip,
    )
    await db.commit()
    return out


@router.post(
    "/refresh",
    response_model=TokenOut,
    summary="Rotate the refresh token (rate-limited per client IP)",
    dependencies=[Depends(limit("refresh"))],
)
async def refresh(body: RefreshIn, request: Request, db: Db, state: State) -> TokenOut:
    now = _now(state)
    row = (
        await db.execute(
            select(RefreshToken, LoginSession, User)
            .join(LoginSession, LoginSession.id == RefreshToken.session_id)
            .join(User, User.id == LoginSession.user_id)
            .where(RefreshToken.token_hash == hash_refresh_token(body.refresh_token))
            .with_for_update(of=[RefreshToken, LoginSession])
        )
    ).first()
    if row is None:
        raise INVALID
    token, login_session, user = row
    if token.used_at is not None:
        if login_session.revoked_at is None:
            login_session.revoked_at = now
            login_session.revoked_reason = "refresh_reuse"
        await audit.record(
            db,
            actor=user.email,
            actor_id=user.id,
            action="auth.refresh_reuse",
            target_type="session",
            target_id=login_session.id,
            ip=client_ip(request),
            reason="a rotated refresh token was presented again; session revoked",
        )
        await db.commit()
        raise INVALID
    if token.expires_at <= now or login_session.revoked_at is not None or not user.is_active:
        raise INVALID
    token.used_at = now
    login_session.last_used_at = now
    out = await _issue(db, state, user, login_session, now)
    await db.commit()
    return out


@private.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="End this login session")
async def logout(principal: CurrentUser, request: Request, db: Db, state: State) -> Response:
    login_session = await db.get(LoginSession, principal.session_id)
    if login_session is not None and login_session.revoked_at is None:
        login_session.revoked_at = _now(state)
        login_session.revoked_reason = "logout"
    await audit.record(
        db,
        actor=principal.actor,
        actor_id=principal.user_id,
        action="auth.logout",
        target_type="session",
        target_id=principal.session_id,
        ip=client_ip(request),
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@private.get("/me", response_model=UserOut, summary="The signed-in user")
async def me(principal: CurrentUser, db: Db) -> UserOut:
    user = await db.get(User, principal.user_id)
    if user is None:  # deleted between the principal check and now
        raise UNAUTHORIZED
    return user_out(user)
