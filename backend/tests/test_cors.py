"""NFR-17: browsers may call the API only from the configured web origin."""

from __future__ import annotations

import pytest

from tests.conftest import Api


async def test_the_web_origin_is_allowed(api: Api) -> None:
    origin = api.state.cfg.cors_origin
    r = await api.client.options(
        "/api/alerts",
        headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
    )
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == origin
    assert r.headers["access-control-allow-credentials"] == "true"


@pytest.mark.parametrize("origin", ["http://evil.example", "http://localhost:3001", "null"])
async def test_other_origins_get_no_cors_grant(api: Api, origin: str) -> None:
    pre = await api.client.options(
        "/api/alerts", headers={"Origin": origin, "Access-Control-Request-Method": "GET"}
    )
    assert pre.status_code == 400
    assert "access-control-allow-origin" not in pre.headers
    simple = await api.client.get("/healthz", headers={"Origin": origin})
    assert "access-control-allow-origin" not in simple.headers


async def test_only_the_needed_methods_and_headers_are_allowed(api: Api) -> None:
    r = await api.client.options(
        "/api/alerts",
        headers={
            "Origin": api.state.cfg.cors_origin,
            "Access-Control-Request-Method": "PUT",
        },
    )
    assert r.status_code == 400
