"""Keyset (cursor) pagination, newest first: ``ORDER BY ts DESC, key DESC`` and the cursor is the
last row's ``(ts, key)``. Stable under concurrent inserts and O(page) at any depth, unlike OFFSET.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import HTTPException, Query, status
from sqlalchemy import Select, and_, or_
from sqlalchemy.orm import InstrumentedAttribute

DEFAULT_LIMIT = 50
MAX_LIMIT = 500

Limit = Annotated[int, Query(ge=1, le=MAX_LIMIT, description="page size")]
Cursor = Annotated[
    str | None, Query(max_length=200, description="next_cursor of the previous page")
]


def encode_cursor(ts: datetime, key: Any) -> str:
    raw = json.dumps([ts.timestamp(), str(key)], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str, key_parse: Callable[[str], Any] = str) -> tuple[datetime, Any]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        ts, key = json.loads(raw)
        return datetime.fromtimestamp(float(ts), tz=UTC), key_parse(str(key))
    except (ValueError, TypeError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="invalid cursor") from exc


def paginate(
    stmt: Select[Any],
    ts_col: InstrumentedAttribute[Any],
    key_col: InstrumentedAttribute[Any],
    cursor: str | None,
    limit: int,
    key_parse: Callable[[str], Any] = str,
) -> Select[Any]:
    """``key_parse`` turns the cursor's key back into the column's type (``uuid.UUID``, ``int``)."""
    if cursor:
        ts, key = decode_cursor(cursor, key_parse)
        stmt = stmt.where(or_(ts_col < ts, and_(ts_col == ts, key_col < key)))
    return stmt.order_by(ts_col.desc(), key_col.desc()).limit(limit + 1)


def next_cursor(
    rows: list[Any], limit: int, ts_of: Any, key_of: Any
) -> tuple[list[Any], str | None]:
    """Trim the extra row ``paginate`` fetched; the next cursor is the last kept row's key."""
    if len(rows) <= limit:
        return rows, None
    kept = rows[:limit]
    return kept, encode_cursor(ts_of(kept[-1]), key_of(kept[-1]))
