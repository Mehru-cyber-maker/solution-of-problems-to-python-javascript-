"""PCAP listing and pre-signed download URLs (FR-36). Every URL handed out is audited."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Annotated, TypeVar

from fastapi import HTTPException, Query, Request, status

from app import audit
from app.api.schemas import PcapOut, PcapUrl
from app.deps import CurrentUser, Db, State, analyst_router, client_ip
from app.pcaps import OBJECT_NAME, PREFIX, PcapStore

router = analyst_router(prefix="/api/pcaps", tags=["pcaps"])
log = logging.getLogger(__name__)
T = TypeVar("T")


def _store(state: State) -> PcapStore:
    if state.pcap_store is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail="PCAP storage not configured"
        )
    return state.pcap_store  # type: ignore[no-any-return]


async def _call(fn: Callable[..., T], *args: object) -> T:
    """Runs a storage call off the event loop.

    A storage failure (MinIO down, bucket missing) answers 503 with a `detail`, like "not
    configured". An unhandled error would be a bare 500 without CORS headers, which a browser
    reports as the whole backend being unreachable.
    """
    try:
        return await asyncio.to_thread(fn, *args)
    except Exception as exc:
        log.warning("pcap storage call failed: %s", type(exc).__name__)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail="PCAP storage unavailable"
        ) from exc


@router.get("", response_model=list[PcapOut], summary="Captures, optionally under a day prefix")
async def list_pcaps(
    state: State,
    prefix: Annotated[str, Query(max_length=11, description="YYYY, YYYY/MM or YYYY/MM/DD")] = "",
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
) -> list[PcapOut]:
    if prefix and not PREFIX.match(prefix):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid prefix")
    store = _store(state)
    objects = await _call(store.list, prefix, limit)
    return [
        PcapOut(
            object_name=o.object_name,
            size=o.size,
            last_modified=o.last_modified,
            metadata=o.metadata,
        )
        for o in objects
    ]


@router.get("/url", response_model=PcapUrl, summary="A short-lived download URL for one capture")
async def pcap_url(
    principal: CurrentUser,
    request: Request,
    db: Db,
    state: State,
    object_name: Annotated[str, Query(max_length=230)],
) -> PcapUrl:
    if not OBJECT_NAME.match(object_name):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid object name")
    ttl = state.cfg.minio_presign_ttl_s
    url = await _call(_store(state).presign, object_name, ttl)
    await audit.record(
        db,
        actor=principal.actor,
        actor_id=principal.user_id,
        action="pcap.url",
        target_type="pcap",
        target_id=object_name[-64:],
        ip=client_ip(request),
        data={"object_name": object_name, "ttl_s": ttl},
    )
    await db.commit()
    return PcapUrl(object_name=object_name, url=url, expires_in=ttl)
