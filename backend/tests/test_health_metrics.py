"""FR-40 / NFR-13: /healthz, /readyz (database + Redis), /metrics and request correlation IDs."""

from __future__ import annotations

from app.config import BackendConfig
from tests.conftest import Api, FakeClock, free_port, make_api, with_cfg


async def test_healthz_needs_no_token(api: Api) -> None:
    r = await api.client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


async def test_readyz_checks_database_and_redis(cfg: BackendConfig, redis_url: str) -> None:
    async for api in make_api(with_cfg(cfg, redis_url=redis_url), FakeClock()):
        r = await api.client.get("/readyz")
        assert r.status_code == 200, r.text
        assert r.json() == {"status": "ready", "checks": {"database": "ok", "redis": "ok"}}


async def test_readyz_is_503_when_redis_is_unreachable(cfg: BackendConfig) -> None:
    dead = f"redis://127.0.0.1:{free_port()}/0"
    async for api in make_api(with_cfg(cfg, redis_url=dead), FakeClock()):
        r = await api.client.get("/readyz")
        assert r.status_code == 503
        body = r.json()
        assert body["checks"]["database"] == "ok"
        assert body["checks"]["redis"].startswith("error")


async def test_readyz_is_503_when_the_database_is_unreachable(
    cfg: BackendConfig, redis_url: str
) -> None:
    dead_db = f"postgresql+asyncpg://nobody@127.0.0.1:{free_port()}/none"
    async for api in make_api(
        with_cfg(cfg, database_url=dead_db, redis_url=redis_url), FakeClock()
    ):
        r = await api.client.get("/readyz")
        assert r.status_code == 503
        assert r.json()["checks"]["database"].startswith("error")
        assert r.json()["checks"]["redis"] == "ok"


async def test_metrics_count_requests_by_route_template(
    api: Api, analyst_h: dict[str, str]
) -> None:
    for _ in range(3):
        await api.client.get("/api/alerts", headers=analyst_h)
    await api.client.get("/api/alerts/00000000-0000-0000-0000-000000000000", headers=analyst_h)
    r = await api.client.get("/metrics")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    text = r.text
    assert 'backend_http_requests_total{method="GET",route="/api/alerts",status="200"} 3.0' in text
    # Route templates, never raw paths (bounded label cardinality; no IDs in metrics).
    assert 'route="/api/alerts/{alert_id}",status="404"' in text
    assert "00000000-0000" not in text
    for name in (
        "backend_ws_clients",
        "backend_ws_messages_dropped_total",
        "backend_stream_entries_persisted",
        "backend_agent_tool_calls",
        "backend_alerts",
    ):
        assert name in text


async def test_request_id_is_echoed_or_generated(api: Api) -> None:
    r = await api.client.get("/healthz", headers={"X-Request-ID": "trace-abc-123"})
    assert r.headers["x-request-id"] == "trace-abc-123"
    generated = (await api.client.get("/healthz")).headers["x-request-id"]
    assert generated
    assert generated != "trace-abc-123"
