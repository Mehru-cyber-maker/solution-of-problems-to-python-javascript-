"""The web e2e stack driver (Phase 8c-2): backend settings for the browser, the ready endpoint."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from e2e.config import E2eConfig
from e2e.stack import Service, free_port
from e2e.webstack import WebStack, serve_state


def _stack(tmp_path: Path) -> WebStack:
    cfg = E2eConfig.from_env({"TEST_DATABASE_URL": "postgresql+asyncpg://u@127.0.0.1:5/postgres"})
    stack = WebStack(cfg, tmp_path, services=(Service.REDIS, Service.BACKEND))
    stack.web_origin = "http://127.0.0.1:3300"
    return stack


def test_backend_allows_the_web_origin_with_a_secure_cookie(tmp_path: Path) -> None:
    stack = _stack(tmp_path)
    env = stack.service_env(Service.BACKEND)
    assert env["CORS_ORIGIN"] == "http://127.0.0.1:3300"
    assert env["REFRESH_COOKIE_SECURE"] == "true"
    # The reference analyst: no API key, no network.
    assert env["LLM_PROVIDER"] == "reference"
    # Only what the web UI talks to is started.
    assert stack.services == (Service.REDIS, Service.BACKEND)


def test_ready_endpoint_serves_the_state_and_nothing_else() -> None:
    port = free_port()
    server = serve_state(port, {"alert_id": "a1", "approval_id": "p1"})
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/state", timeout=5) as r:
            assert json.loads(r.read()) == {"alert_id": "a1", "approval_id": "p1"}
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/other", timeout=5)
        assert err.value.code == 404
    finally:
        server.shutdown()
