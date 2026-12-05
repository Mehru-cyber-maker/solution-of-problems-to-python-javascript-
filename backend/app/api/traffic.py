"""Drones, messages (by stream ID and time range) and traffic statistics (FR-29)."""

from __future__ import annotations

import ipaddress
from datetime import datetime
from typing import Annotated

from fastapi import HTTPException, Path, Query, status
from sqlalchemy import select, text

from app.api.pagination import Cursor, Limit, next_cursor, paginate
from app.api.schemas import DroneOut, Page, TrafficBucket, TrafficStats
from app.convert import dt, message_contract
from app.db.models import Drone, Message
from app.deps import Db, State, analyst_router
from dronenet_common import Direction, WsMessage

drones = analyst_router(prefix="/api/drones", tags=["drones"])
messages = analyst_router(prefix="/api/messages", tags=["messages"])
stats = analyst_router(prefix="/api/stats", tags=["stats"])

STREAM_ID = r"^[0-9]+-[0-9]+$"
Epoch = Annotated[float | None, Query(ge=0, description="Unix epoch seconds (UTC)")]
DroneId = Annotated[int | None, Query(ge=1, le=255)]
MAX_STATS_RANGE_S = 7 * 24 * 3600


def drone_out(d: Drone) -> DroneOut:
    return DroneOut(
        drone_id=d.drone_id,
        name=d.name,
        first_seen=d.first_seen.timestamp(),
        last_seen=d.last_seen.timestamp(),
    )


@drones.get("", response_model=list[DroneOut], summary="Drones seen on the proxied links")
async def list_drones(db: Db) -> list[DroneOut]:
    rows = (await db.execute(select(Drone).order_by(Drone.drone_id))).scalars()
    return [drone_out(d) for d in rows]


@drones.get("/{drone_id}", response_model=DroneOut, summary="One drone")
async def get_drone(drone_id: Annotated[int, Path(ge=1, le=255)], db: Db) -> DroneOut:
    d = await db.get(Drone, drone_id)
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="drone not found")
    return drone_out(d)


@messages.get("", response_model=Page[WsMessage], summary="Messages, newest first, filtered")
async def list_messages(
    db: Db,
    drone_id: DroneId = None,
    msg_type: Annotated[str | None, Query(pattern=r"^[A-Z0-9_]+$", max_length=64)] = None,
    sys_id: Annotated[int | None, Query(ge=0, le=255)] = None,
    src_ip: Annotated[str | None, Query(max_length=45)] = None,
    src_port: Annotated[int | None, Query(ge=0, le=65535)] = None,
    direction: Direction | None = None,
    since: Epoch = None,
    until: Epoch = None,
    limit: Limit = 100,
    cursor: Cursor = None,
) -> Page[WsMessage]:
    stmt = select(Message)
    if drone_id is not None:
        stmt = stmt.where(Message.drone_id == drone_id)
    if msg_type is not None:
        stmt = stmt.where(Message.msg_type == msg_type)
    if sys_id is not None:
        stmt = stmt.where(Message.sys_id == sys_id)
    if src_ip is not None:
        stmt = stmt.where(Message.src_ip == _ip(src_ip))
    if src_port is not None:
        stmt = stmt.where(Message.src_port == src_port)
    if direction is not None:
        stmt = stmt.where(Message.direction == direction.value)
    if since is not None:
        stmt = stmt.where(Message.ts >= dt(since))
    if until is not None:
        stmt = stmt.where(Message.ts <= dt(until))
    rows = list(
        (await db.execute(paginate(stmt, Message.ts, Message.msg_id, cursor, limit))).scalars()
    )
    kept, nxt = next_cursor(rows, limit, lambda r: r.ts, lambda r: r.msg_id)
    return Page[WsMessage](items=[message_contract(r) for r in kept], next_cursor=nxt)


@messages.get("/{msg_id}", response_model=WsMessage, summary="One message by stream entry ID")
async def get_message(
    msg_id: Annotated[str, Path(pattern=STREAM_ID, max_length=32)], db: Db
) -> WsMessage:
    row = (await db.execute(select(Message).where(Message.msg_id == msg_id).limit(1))).scalar()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="message not found")
    return message_contract(row)


@stats.get("/traffic", response_model=TrafficStats, summary="Traffic per minute, type, direction")
async def traffic(
    db: Db,
    state: State,
    drone_id: DroneId = None,
    since: Epoch = None,
    until: Epoch = None,
) -> TrafficStats:
    end = until if until is not None else state.clock()
    start = since if since is not None else end - 15 * 60
    if end <= start or end - start > MAX_STATS_RANGE_S:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, detail="need since < until and a range of at most 7 days"
        )
    rows = (
        await db.execute(
            text(
                "SELECT bucket, drone_id, msg_type, direction, n, bytes, unsigned_n "
                "FROM messages_1m WHERE bucket >= :start AND bucket < :end "
                "AND (CAST(:drone AS smallint) IS NULL OR drone_id = CAST(:drone AS smallint)) "
                "ORDER BY bucket, drone_id, msg_type, direction"
            ),
            {"start": _floor_minute(start), "end": dt(end), "drone": drone_id},
        )
    ).all()
    buckets = [
        TrafficBucket(
            bucket=r.bucket.timestamp(),
            drone_id=r.drone_id,
            msg_type=r.msg_type,
            direction=r.direction,
            n=int(r.n),
            bytes=int(r.bytes or 0),
            unsigned_n=int(r.unsigned_n),
        )
        for r in rows
    ]
    by_type: dict[str, int] = {}
    for b in buckets:
        by_type[b.msg_type] = by_type.get(b.msg_type, 0) + b.n
    return TrafficStats(
        since=start,
        until=end,
        total_messages=sum(b.n for b in buckets),
        total_bytes=sum(b.bytes for b in buckets),
        by_type=dict(sorted(by_type.items(), key=lambda kv: -kv[1])),
        buckets=buckets,
    )


def _floor_minute(ts: float) -> datetime:
    return dt(ts - ts % 60)


def _ip(value: str) -> str:
    try:
        return str(ipaddress.ip_address(value))
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid src_ip") from exc
