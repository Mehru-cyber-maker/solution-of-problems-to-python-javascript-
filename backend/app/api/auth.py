"""Login, refresh-token rotation, logout and the current user (FR-27, NFR-14).

Refresh tokens rotate on every use. Presenting an already-used refresh token means it was copied
(stolen or replayed): the whole login session is revoked and the event is audited.

The web UI keeps its refresh token in an httpOnly, SameSite=Strict cookie scoped to
``/api/auth`` (ADR-0014): login with ``refresh_in_cookie`` sets it, a refresh without a token in
the body reads and rotates it, logout clears it. Scripts keep passing the token in the JSON body.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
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
from app.ratelimit import check_login_account, count_failed_login, limit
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

REFRESH_COOKIE = "sentinel_refresh"
REFRESH_COOKIE_PATH = "/api/auth"


def _set_refresh_cookie(response: Response, state: AppState, token: str, max_age: int) -> None:
    response.set_cookie(
        REFRESH_COOKIE,
        token,
        max_age=max_age,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=state.cfg.refresh_cookie_secure,
        samesite="strict",
    )


def _clear_refresh_cookie(response: Response, state: AppState) -> None:
    response.delete_cookie(
        REFRESH_COOKIE,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=state.cfg.refresh_cookie_secure,
        samesite="strict",
    )


def _to_cookie(response: Response, state: AppState, out: TokenOut) -> TokenOut:
    """Move the refresh token from the body into the cookie."""
    if out.refresh_token is not None:
        _set_refresh_cookie(response, state, out.refresh_token, out.refresh_expires_in)
    return out.model_copy(update={"refresh_token": None})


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
async def login(
    body: LoginIn, request: Request, response: Response, db: Db, state: State
) -> TokenOut:
    now = _now(state)
    ip = client_ip(request)
    check_login_account(state, body.email)  # before any password work, from any address
    user = (await db.execute(select(User).where(User.email == body.email))).scalar_one_or_none()
    ok = verify_password(user.password_hash if user else None, body.password)
    if not ok or user is None or not user.is_active:
        count_failed_login(state, body.email)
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
    return _to_cookie(response, state, out) if body.refresh_in_cookie else out


@router.post(
    "/refresh",
    response_model=TokenOut,
    summary="Rotate the refresh token (rate-limited per client IP)",
    dependencies=[Depends(limit("refresh"))],
)
async def refresh(
    request: Request, response: Response, db: Db, state: State, body: RefreshIn | None = None
) -> TokenOut | JSONResponse:
    presented = body.refresh_token if body is not None else None
    if presented is not None:
        return await _rotate(presented, request, db, state)
    # Cookie mode (the web UI). SameSite=Strict keeps the cookie off cross-site requests; refuse
    # a foreign Origin as well, so a cookie refresh only ever answers the web origin.
    origin = request.headers.get("origin")
    if origin is not None and origin != state.cfg.cors_origin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="origin not allowed")
    cookie = request.cookies.get(REFRESH_COOKIE)
    if not cookie or not 16 <= len(cookie) <= 256:
        return _invalid_clearing_cookie(state)
    try:
        out = await _rotate(cookie, request, db, state)
    except HTTPException as e:
        if e.status_code == status.HTTP_401_UNAUTHORIZED:
            return _invalid_clearing_cookie(state)
        raise
    return _to_cookie(response, state, out)


def _invalid_clearing_cookie(state: AppState) -> JSONResponse:
    r = JSONResponse({"detail": INVALID.detail}, status_code=status.HTTP_401_UNAUTHORIZED)
    _clear_refresh_cookie(r, state)
    return r


async def _rotate(presented: str, request: Request, db: Db, state: AppState) -> TokenOut:
    now = _now(state)
    row = (
        await db.execute(
            select(RefreshToken, LoginSession, User)
            .join(LoginSession, LoginSession.id == RefreshToken.session_id)
            .join(User, User.id == LoginSession.user_id)
            .where(RefreshToken.token_hash == hash_refresh_token(presented))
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
    if state.hub is not None:  # this session's live sockets stop now, not when the token expires
        state.hub.close_sessions({str(principal.session_id)}, "logged out")
    out = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_refresh_cookie(out, state)
    return out


@private.get("/me", response_model=UserOut, summary="The signed-in user")
async def me(principal: CurrentUser, db: Db) -> UserOut:
    user = await db.get(User, principal.user_id)
    if user is None:  # deleted between the principal check and now
        raise UNAUTHORIZED
    return user_out(user)
