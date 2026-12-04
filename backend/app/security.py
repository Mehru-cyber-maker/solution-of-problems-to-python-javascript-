"""Passwords (argon2id), access tokens (JWT, HS256, ≤ 15 min) and refresh tokens (opaque, rotated).

- Passwords are hashed with argon2id (argon2-cffi defaults; rehashed on login when the parameters
  change). A login for an unknown e-mail still runs one verification against a dummy hash, so the
  response time does not reveal which accounts exist.
- Access tokens carry ``sub`` (user id), ``role``, ``sid`` (session id), ``typ="access"``, ``iat``,
  ``exp`` and ``jti``. Every request also checks that the user is active and the session is not
  revoked, so logout and reuse detection take effect immediately (NFR-14).
- Refresh tokens are 256-bit random strings; only their SHA-256 is stored.
"""

from __future__ import annotations

import hashlib
import secrets
import time
import uuid
from dataclasses import dataclass
from enum import StrEnum

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

ALGORITHM = "HS256"
MIN_PASSWORD_LEN = 12
CLOCK_SKEW_S = 60

_hasher = PasswordHasher()  # argon2id
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


class Role(StrEnum):
    ADMIN = "admin"
    ANALYST = "analyst"


class TokenError(Exception):
    """Invalid, expired or wrong-type token (mapped to HTTP 401)."""


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD_LEN:
        raise ValueError(f"password must be at least {MIN_PASSWORD_LEN} characters")
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    """Constant work whether or not the user exists (pass ``None`` for an unknown user)."""
    try:
        _hasher.verify(password_hash or _DUMMY_HASH, password)
    except (VerificationError, InvalidHashError):
        return False
    return password_hash is not None


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


@dataclass(frozen=True)
class AccessClaims:
    user_id: uuid.UUID
    role: Role
    session_id: uuid.UUID
    expires_at: float


def issue_access_token(
    secret: str, user_id: uuid.UUID, role: Role, session_id: uuid.UUID, ttl_s: int, *, now: float
) -> tuple[str, float]:
    exp = now + ttl_s
    claims = {
        "sub": str(user_id),
        "role": role.value,
        "sid": str(session_id),
        "typ": "access",
        "iat": int(now),
        "exp": int(exp),
        "jti": secrets.token_hex(8),
    }
    return jwt.encode(claims, secret, algorithm=ALGORITHM), exp


def decode_access_token(secret: str, token: str, *, now: float | None = None) -> AccessClaims:
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],  # never accept "none" or an attacker-chosen algorithm
            # Times are checked below against the app's clock (injectable in tests), not here.
            options={
                "require": ["sub", "role", "sid", "typ", "exp", "iat"],
                "verify_exp": False,
                "verify_iat": False,
                "verify_nbf": False,
            },
        )
    except jwt.PyJWTError as exc:
        raise TokenError(f"invalid token: {exc.__class__.__name__}") from exc
    if claims.get("typ") != "access":
        raise TokenError("not an access token")
    current = time.time() if now is None else now
    if float(claims["exp"]) <= current:
        raise TokenError("token expired")
    if float(claims["iat"]) > current + CLOCK_SKEW_S:
        raise TokenError("token issued in the future")
    try:
        return AccessClaims(
            user_id=uuid.UUID(claims["sub"]),
            role=Role(claims["role"]),
            session_id=uuid.UUID(claims["sid"]),
            expires_at=float(claims["exp"]),
        )
    except ValueError as exc:
        raise TokenError("malformed claims") from exc


def new_refresh_token() -> tuple[str, str]:
    """(token for the client, SHA-256 hex stored in the database)."""
    token = secrets.token_urlsafe(32)
    return token, hash_refresh_token(token)


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
