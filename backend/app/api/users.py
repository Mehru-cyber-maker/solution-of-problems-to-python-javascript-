"""User management (admin only). Users are deactivated, never deleted (audit history keeps them)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import HTTPException, Request, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app import audit
from app.api.auth import user_out
from app.api.pagination import Cursor, Limit, next_cursor, paginate
from app.api.schemas import Page, UserCreate, UserOut, UserUpdate
from app.db.models import Session as LoginSession
from app.db.models import User
from app.deps import CurrentAdmin, Db, State, admin_router, client_ip
from app.security import hash_password

router = admin_router(prefix="/api/users", tags=["users"])


@router.get("", response_model=Page[UserOut], summary="List users")
async def list_users(db: Db, limit: Limit = 50, cursor: Cursor = None) -> Page[UserOut]:
    stmt = paginate(select(User), User.created_at, User.id, cursor, limit, uuid.UUID)
    rows = list((await db.execute(stmt)).scalars())
    kept, nxt = next_cursor(rows, limit, lambda u: u.created_at, lambda u: u.id)
    return Page[UserOut](items=[user_out(u) for u in kept], next_cursor=nxt)


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED, summary="Add a user")
async def create_user(
    body: UserCreate, admin: CurrentAdmin, request: Request, db: Db, state: State
) -> UserOut:
    user = User(email=body.email, password_hash=hash_password(body.password), role=body.role)
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="e-mail already registered") from exc
    await audit.record(
        db,
        actor=admin.actor,
        actor_id=admin.user_id,
        action="user.create",
        target_type="user",
        target_id=user.id,
        ip=client_ip(request),
        data={"email": user.email, "role": user.role},
    )
    await db.commit()
    await db.refresh(user)
    return user_out(user)


@router.patch("/{user_id}", response_model=UserOut, summary="Change role, activation or password")
async def update_user(
    user_id: uuid.UUID,
    body: UserUpdate,
    admin: CurrentAdmin,
    request: Request,
    db: Db,
    state: State,
) -> UserOut:
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="user not found")
    if user.id == admin.user_id and (body.role == "analyst" or body.is_active is False):
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="admins cannot demote or deactivate themselves"
        )
    changes: dict[str, object] = {}
    if body.role is not None and body.role != user.role:
        changes["role"] = [user.role, body.role]
        user.role = body.role
    if body.is_active is not None and body.is_active != user.is_active:
        changes["is_active"] = [user.is_active, body.is_active]
        user.is_active = body.is_active
    if body.password is not None:
        changes["password"] = "reset"  # noqa: S105 - an audit marker, not a password
        user.password_hash = hash_password(body.password)
    if changes.keys() & {"is_active", "password", "role"}:
        # End every login session: the change applies at once, not at token expiry.
        await db.execute(
            update(LoginSession)
            .where(LoginSession.user_id == user.id, LoginSession.revoked_at.is_(None))
            .values(
                revoked_at=datetime.fromtimestamp(state.clock(), tz=UTC),
                revoked_reason="user_updated",
            )
        )
    await audit.record(
        db,
        actor=admin.actor,
        actor_id=admin.user_id,
        action="user.update",
        target_type="user",
        target_id=user.id,
        reason=body.reason,
        ip=client_ip(request),
        data=changes,
    )
    await db.commit()
    await db.refresh(user)
    return user_out(user)
