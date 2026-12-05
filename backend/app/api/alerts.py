"""Alerts (``mav:alerts``) and incidents with similarity search (FR-29, FR-37)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import HTTPException, Query, Request, status
from sqlalchemy import select

from app import audit
from app.api.pagination import Cursor, Limit, next_cursor, paginate
from app.api.schemas import (
    AlertOut,
    AlertStatusUpdate,
    IncidentIn,
    IncidentMatch,
    IncidentOut,
    IncidentUpdate,
    Page,
)
from app.api.traffic import DroneId, Epoch
from app.convert import alert_out, dt, incident_out, message_contract
from app.db.models import Alert, Incident, Message
from app.deps import CurrentUser, Db, State, analyst_router, client_ip
from app.embeddings import incident_text
from dronenet_common import AlertStatus, AttackType, WsMessage

alerts = analyst_router(prefix="/api/alerts", tags=["alerts"])
incidents = analyst_router(prefix="/api/incidents", tags=["incidents"])

MAX_EVIDENCE = 200


async def _alert(db: Db, alert_id: uuid.UUID) -> Alert:
    row = await db.get(Alert, alert_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="alert not found")
    return row


@alerts.get("", response_model=Page[AlertOut], summary="Alerts, newest first, filtered")
async def list_alerts(
    db: Db,
    status_: Annotated[AlertStatus | None, Query(alias="status")] = None,
    attack_type: AttackType | None = None,
    drone_id: DroneId = None,
    min_score: Annotated[float | None, Query(ge=0, le=1)] = None,
    since: Epoch = None,
    until: Epoch = None,
    limit: Limit = 50,
    cursor: Cursor = None,
) -> Page[AlertOut]:
    stmt = select(Alert)
    if status_ is not None:
        stmt = stmt.where(Alert.status == status_.value)
    if attack_type is not None:
        stmt = stmt.where(Alert.attack_type == attack_type.value)
    if drone_id is not None:
        stmt = stmt.where(Alert.drone_id == drone_id)
    if min_score is not None:
        stmt = stmt.where(Alert.score >= min_score)
    if since is not None:
        stmt = stmt.where(Alert.ts >= dt(since))
    if until is not None:
        stmt = stmt.where(Alert.ts <= dt(until))
    stmt = paginate(stmt, Alert.ts, Alert.alert_id, cursor, limit, uuid.UUID)
    rows = list((await db.execute(stmt)).scalars())
    kept, nxt = next_cursor(rows, limit, lambda r: r.ts, lambda r: r.alert_id)
    return Page[AlertOut](items=[alert_out(r) for r in kept], next_cursor=nxt)


@alerts.get("/{alert_id}", response_model=AlertOut, summary="One alert")
async def get_alert(alert_id: uuid.UUID, db: Db) -> AlertOut:
    return alert_out(await _alert(db, alert_id))


@alerts.get(
    "/{alert_id}/evidence",
    response_model=list[WsMessage],
    summary="The messages an alert cites, in the order it cites them",
)
async def alert_evidence(alert_id: uuid.UUID, db: Db) -> list[WsMessage]:
    row = await _alert(db, alert_id)
    ids = list(row.evidence_msg_ids)[:MAX_EVIDENCE]
    found = {
        m.msg_id: m
        for m in (await db.execute(select(Message).where(Message.msg_id.in_(ids)))).scalars()
    }
    return [message_contract(found[i]) for i in ids if i in found]


@alerts.patch("/{alert_id}", response_model=AlertOut, summary="Change an alert's status (audited)")
async def update_alert(
    alert_id: uuid.UUID,
    body: AlertStatusUpdate,
    principal: CurrentUser,
    request: Request,
    db: Db,
    state: State,
) -> AlertOut:
    row = await _alert(db, alert_id)
    if row.status == AlertStatus.AWAITING_APPROVAL.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="alert is awaiting an approval decision; decide the approval instead",
        )
    previous = row.status
    row.status = body.status
    row.updated_at = datetime.fromtimestamp(state.clock(), tz=UTC)
    await audit.record(
        db,
        actor=principal.actor,
        actor_id=principal.user_id,
        action="alert.status",
        target_type="alert",
        target_id=row.alert_id,
        reason=body.reason,
        ip=client_ip(request),
        data={"from": previous, "to": body.status},
    )
    await db.commit()
    return alert_out(row)


# ── incidents ───────────────────────────────────────────────────────────────────
async def _incident(db: Db, incident_id: uuid.UUID) -> Incident:
    row = await db.get(Incident, incident_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="incident not found")
    return row


def _embed(state: State, row: Incident) -> None:
    text = incident_text(row.title, row.summary, row.attack_type, row.notes, row.drone_id)
    row.embedding = state.embedder.embed(text)
    row.embedding_model = state.embedder.name


@incidents.get("", response_model=Page[IncidentOut], summary="Incidents, newest first")
async def list_incidents(
    db: Db,
    attack_type: AttackType | None = None,
    drone_id: DroneId = None,
    limit: Limit = 50,
    cursor: Cursor = None,
) -> Page[IncidentOut]:
    stmt = select(Incident)
    if attack_type is not None:
        stmt = stmt.where(Incident.attack_type == attack_type.value)
    if drone_id is not None:
        stmt = stmt.where(Incident.drone_id == drone_id)
    stmt = paginate(stmt, Incident.created_at, Incident.id, cursor, limit, uuid.UUID)
    rows = list((await db.execute(stmt)).scalars())
    kept, nxt = next_cursor(rows, limit, lambda r: r.created_at, lambda r: r.id)
    return Page[IncidentOut](items=[incident_out(r) for r in kept], next_cursor=nxt)


@incidents.get(
    "/search", response_model=list[IncidentMatch], summary="Similar past incidents (pgvector)"
)
async def search_incidents(
    db: Db,
    state: State,
    q: Annotated[str, Query(min_length=1, max_length=2000, description="free text")],
    k: Annotated[int, Query(ge=1, le=50)] = 5,
) -> list[IncidentMatch]:
    return await similar_incidents(db, state, q, k)


async def similar_incidents(db: Db, state: State, text: str, k: int) -> list[IncidentMatch]:
    vec = state.embedder.embed(text)
    distance = Incident.embedding.cosine_distance(vec).label("distance")
    rows = (await db.execute(select(Incident, distance).order_by(distance).limit(k))).all()
    return [
        IncidentMatch(incident=incident_out(r[0]), similarity=round(1.0 - float(r[1]), 6))
        for r in rows
    ]


@incidents.get("/{incident_id}", response_model=IncidentOut, summary="One incident")
async def get_incident(incident_id: uuid.UUID, db: Db) -> IncidentOut:
    return incident_out(await _incident(db, incident_id))


@incidents.post(
    "", response_model=IncidentOut, status_code=status.HTTP_201_CREATED, summary="Open an incident"
)
async def create_incident(
    body: IncidentIn, principal: CurrentUser, request: Request, db: Db, state: State
) -> IncidentOut:
    now = datetime.fromtimestamp(state.clock(), tz=UTC)
    row = Incident(
        title=body.title,
        summary=body.summary,
        attack_type=body.attack_type.value if body.attack_type else None,
        drone_id=body.drone_id,
        alert_ids=list(body.alert_ids),
        notes=body.notes,
        created_by=principal.user_id,
        created_at=now,
        updated_at=now,
    )
    _embed(state, row)
    db.add(row)
    await db.flush()
    await audit.record(
        db,
        actor=principal.actor,
        actor_id=principal.user_id,
        action="incident.create",
        target_type="incident",
        target_id=row.id,
        ip=client_ip(request),
        data={"alert_ids": [str(a) for a in body.alert_ids]},
    )
    await db.commit()
    return incident_out(row)


@incidents.patch("/{incident_id}", response_model=IncidentOut, summary="Edit an incident")
async def update_incident(
    incident_id: uuid.UUID,
    body: IncidentUpdate,
    principal: CurrentUser,
    request: Request,
    db: Db,
    state: State,
) -> IncidentOut:
    row = await _incident(db, incident_id)
    changed = body.model_dump(exclude_none=True)
    for key, value in changed.items():
        setattr(row, key, list(value) if key == "alert_ids" else value)
    row.updated_at = datetime.fromtimestamp(state.clock(), tz=UTC)
    _embed(state, row)
    await audit.record(
        db,
        actor=principal.actor,
        actor_id=principal.user_id,
        action="incident.update",
        target_type="incident",
        target_id=row.id,
        ip=client_ip(request),
        data={"fields": sorted(changed)},
    )
    await db.commit()
    return incident_out(row)
