"""``/healthz`` (process up), ``/readyz`` (database and Redis reachable) and ``/metrics``
(Prometheus text). Public on purpose: compose healthchecks and the scraper have no token; they
reveal no data. In compose the API is published on 127.0.0.1 only (NFR-17)."""

from __future__ import annotations

import asyncio

from fastapi import Response, status
from sqlalchemy import text

from app.deps import State, public_router
from app.metrics import CONTENT_TYPE

router = public_router(tags=["health"])


@router.get("/healthz", summary="Process is up")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz", summary="Dependencies are reachable")
async def readyz(state: State, response: Response) -> dict[str, object]:
    checks: dict[str, str] = {}
    try:
        async with asyncio.timeout(2):
            async with state.engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as exc:
        checks["database"] = f"error: {exc.__class__.__name__}"
    try:
        async with asyncio.timeout(2):
            await state.redis.ping()
        checks["redis"] = "ok"
    except Exception as exc:
        checks["redis"] = f"error: {exc.__class__.__name__}"
    ready = all(v == "ok" for v in checks.values())
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ready" if ready else "not ready", "checks": checks}


@router.get("/metrics", summary="Prometheus metrics", response_class=Response)
async def metrics(state: State) -> Response:
    return Response(state.metrics.render(), media_type=CONTENT_TYPE)
