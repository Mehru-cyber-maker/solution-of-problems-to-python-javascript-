"""FastAPI application factory.

``create_app(cfg)`` wires the database, Redis, the stream consumers (``mav:messages``,
``mav:alerts``, ``agent:steps`` → PostgreSQL), the Sentinel agent (alert trigger, investigations,
chat) and the ``/ws/live`` hub. Tests pass their own Redis
client, clock and stores; ``python -m app`` runs it under uvicorn.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.registry import ROUTERS
from app.config import BackendConfig
from app.db.session import make_engine, make_sessionmaker
from app.deps import AppState
from app.embeddings import HashingEmbedder
from app.metrics import Metrics
from app.pcaps import make_store
from app.requestctx import RequestContextMiddleware

log = logging.getLogger("backend")

TAGS = [
    {
        "name": "auth",
        "description": "Login, token refresh and logout (JWT access + rotating refresh)",
    },
    {"name": "users", "description": "User management (admin)"},
    {"name": "drones", "description": "Simulated drones seen on the proxied links"},
    {"name": "messages", "description": "Decoded MAVLink messages (mav:messages)"},
    {"name": "stats", "description": "Traffic statistics from the 1-minute aggregate"},
    {"name": "alerts", "description": "Detections (mav:alerts)"},
    {"name": "incidents", "description": "Incidents and similarity search (pgvector)"},
    {
        "name": "approvals",
        "description": "Block requests and admin decisions (reason required; four-eyes)",
    },
    {"name": "blocks", "description": "Approved blocks: list, unblock and renew (admin)"},
    {"name": "controls", "description": "mav:control entries (outbox) written by decisions"},
    {"name": "agent", "description": "Sentinel agent: investigations, chat, runs and steps"},
    {"name": "reports", "description": "Investigation reports"},
    {"name": "settings", "description": "Admin settings: thresholds, rules, lifetimes, limits"},
    {"name": "pcaps", "description": "Packet captures via short-lived pre-signed URLs"},
    {"name": "audit", "description": "Append-only audit log (admin)"},
    {
        "name": "components",
        "description": "Drone Anatomy: component catalogue, live risk, metrics and SHAP",
    },
    {"name": "demo", "description": "Run a catalogued attack scenario (admin, DEMO_MODE only)"},
    {"name": "health", "description": "Health, readiness and Prometheus metrics"},
]


def create_app(
    cfg: BackendConfig,
    *,
    redis: Any | None = None,
    clock: Callable[[], float] = time.time,
    pcap_store: Any | None = None,
    model_provider: Any | None = None,
    agent_cfg: Any | None = None,
    agent_llm: Any = "env",
    agent_tools: Any | None = None,
) -> FastAPI:
    metrics = Metrics()
    engine = make_engine(cfg.database_url)
    state = AppState(
        cfg=cfg,
        engine=engine,
        sessions=make_sessionmaker(engine),
        metrics=metrics,
        redis=redis,
        clock=clock,
        pcap_store=pcap_store if pcap_store is not None else make_store(cfg),
        embedder=HashingEmbedder(),
        model_provider=model_provider,
    )
    from agent.service import AgentService

    agent_kwargs: dict[str, Any] = {"cfg": agent_cfg, "tools": agent_tools}
    if agent_llm != "env":
        agent_kwargs["llm"] = agent_llm  # tests: a scripted LLM, or None (deterministic only)
    state.agent = AgentService(state, **agent_kwargs)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owned = None
        if state.redis is None:  # lazy: connects on first use; /readyz reports reachability
            from redis.asyncio import Redis

            state.redis = owned = Redis.from_url(cfg.redis_url)
        await _start_background(state)
        log.info("backend started", extra={"version": __version__})
        try:
            yield
        finally:
            if state.agent is not None:
                await state.agent.aclose()
            if state.demo is not None:
                await state.demo.aclose()
            for task in state.background:
                task.cancel()
            await asyncio.gather(*state.background, return_exceptions=True)
            state.background.clear()
            if owned is not None:
                await owned.aclose()
            await engine.dispose()

    app = FastAPI(
        title="DroneNet Sentinel API",
        version=__version__,
        openapi_tags=TAGS,
        lifespan=lifespan,
    )
    app.state.sentinel = state
    for router in ROUTERS:
        app.include_router(router)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[cfg.cors_origin],  # the web origin only (NFR-17)
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
    )
    app.add_middleware(RequestContextMiddleware, metrics=metrics)
    return app


async def _start_background(state: AppState) -> None:
    cfg = state.cfg
    if state.redis is None:
        return
    if cfg.consumers_enabled:
        from app.consumers import start_consumers

        state.background += start_consumers(state)
    if state.agent is not None:
        state.background += state.agent.start()
    if cfg.sweep_enabled:
        from app.jobs import run_sweeper

        state.background.append(asyncio.create_task(run_sweeper(state), name="approval-sweep"))
    if cfg.ws_enabled:
        from app.live import LiveHub

        state.hub = LiveHub(state)
        state.background += state.hub.start()
