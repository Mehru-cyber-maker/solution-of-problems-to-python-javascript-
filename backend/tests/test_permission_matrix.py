"""NFR-13: role-based access control, deny by default, covering 100 % of routes.

1. Every HTTP route is in ``POLICY`` (a new route fails this test until it is classified).
2. Every non-public route carries a role dependency from ``app.deps`` with exactly that policy.
3. Each route is called anonymously (→ 401 unless public), as an analyst (→ 403 on admin routes) and
   as an admin (never 401/403). Validation errors (422) or 404s are fine: access was granted.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from fastapi.routing import APIRoute, APIWebSocketRoute, iter_route_contexts

from tests.conftest import Api, Users

PUBLIC, ANY, ADMIN = "public", "any", "admin"

POLICY: dict[tuple[str, str], str] = {
    ("GET", "/healthz"): PUBLIC,
    ("GET", "/readyz"): PUBLIC,
    ("GET", "/metrics"): PUBLIC,
    ("POST", "/api/auth/login"): PUBLIC,
    ("POST", "/api/auth/refresh"): PUBLIC,
    ("POST", "/api/auth/logout"): ANY,
    ("GET", "/api/auth/me"): ANY,
    ("GET", "/api/users"): ADMIN,
    ("POST", "/api/users"): ADMIN,
    ("PATCH", "/api/users/{user_id}"): ADMIN,
    ("GET", "/api/drones"): ANY,
    ("GET", "/api/drones/{drone_id}"): ANY,
    ("GET", "/api/messages"): ANY,
    ("GET", "/api/messages/{msg_id}"): ANY,
    ("GET", "/api/stats/traffic"): ANY,
    ("GET", "/api/alerts"): ANY,
    ("GET", "/api/alerts/{alert_id}"): ANY,
    ("PATCH", "/api/alerts/{alert_id}"): ANY,
    ("GET", "/api/alerts/{alert_id}/evidence"): ANY,
    ("GET", "/api/incidents"): ANY,
    ("POST", "/api/incidents"): ANY,
    ("GET", "/api/incidents/search"): ANY,
    ("GET", "/api/incidents/{incident_id}"): ANY,
    ("PATCH", "/api/incidents/{incident_id}"): ANY,
    ("GET", "/api/approvals"): ANY,
    ("POST", "/api/approvals"): ANY,  # analysts may *request* a block (target from evidence)
    ("GET", "/api/approvals/{approval_id}"): ANY,
    ("POST", "/api/approvals/{approval_id}/approve"): ADMIN,
    ("POST", "/api/approvals/{approval_id}/reject"): ADMIN,
    ("GET", "/api/blocks"): ANY,
    ("GET", "/api/blocks/{block_id}"): ANY,
    ("POST", "/api/blocks/{block_id}/unblock"): ADMIN,
    ("POST", "/api/blocks/{block_id}/renew"): ADMIN,
    ("GET", "/api/controls"): ANY,
    ("GET", "/api/agent/runs"): ANY,
    ("POST", "/api/agent/runs"): ANY,
    ("GET", "/api/agent/runs/{run_id}"): ANY,
    ("POST", "/api/agent/chat"): ANY,
    ("GET", "/api/agent/runs/{run_id}/steps"): ANY,
    ("GET", "/api/reports"): ANY,
    ("GET", "/api/reports/{report_id}"): ANY,
    ("GET", "/api/settings"): ANY,
    ("PATCH", "/api/settings"): ADMIN,
    ("GET", "/api/pcaps"): ANY,
    ("GET", "/api/pcaps/url"): ANY,
    ("GET", "/api/audit"): ADMIN,
    ("GET", "/api/components"): ANY,
    ("GET", "/api/components/{component_id}"): ANY,
    ("GET", "/api/components/{component_id}/shap"): ANY,
    ("GET", "/api/demo/scenarios"): ANY,
    ("GET", "/api/demo/runs/current"): ANY,
    ("POST", "/api/demo/scenarios/{scenario_id}/run"): ADMIN,  # also needs DEMO_MODE=true
}
# WebSocket routes authenticate inside the handler (subprotocol token; tests/test_ws_live.py).
WS_POLICY = {"/ws/live": ANY}

PARAMS = {
    "user_id": str(uuid.uuid4()),
    "drone_id": "1",
    "msg_id": "1-0",
    "alert_id": str(uuid.uuid4()),
    "incident_id": str(uuid.uuid4()),
    "approval_id": str(uuid.uuid4()),
    "block_id": str(uuid.uuid4()),
    "run_id": str(uuid.uuid4()),
    "report_id": str(uuid.uuid4()),
    "component_id": "cmp_gnss",
    "scenario_id": "not-catalogued",  # access is checked before the catalogue: 404 for admins
}
QUERY = {
    "/api/incidents/search": {"q": "flooding"},
    "/api/pcaps/url": {"object_name": "2026/12/04/x.pcap"},
}


def _routes(app: Any) -> list[tuple[str, str, APIRoute]]:
    # FastAPI >= 0.16x keeps included routers nested; iter_route_contexts flattens them and gives
    # each route's effective path (prefixes included) and its own dependencies (router ones too).
    out = []
    for ctx in iter_route_contexts(app.router.routes):
        if isinstance(ctx.route, APIRoute):
            for method in sorted(ctx.route.methods - {"HEAD", "OPTIONS"}):
                out.append((method, ctx.path, ctx.route))
    return out


def _roles(route: APIRoute) -> set[frozenset[str]]:
    found: set[frozenset[str]] = set()
    stack = list(route.dependant.dependencies)
    while stack:
        dep = stack.pop()
        roles = getattr(dep.call, "roles", None)
        if roles is not None:
            found.add(frozenset(r.value for r in roles))
        stack.extend(dep.dependencies)
    return found


async def test_every_route_has_a_declared_policy(api: Api) -> None:
    routes = {(m, p) for m, p, _ in _routes(api.app)}
    assert routes == set(
        POLICY
    ), f"unclassified: {sorted(routes - set(POLICY))}; stale: {sorted(set(POLICY) - routes)}"
    ws = {
        c.path
        for c in iter_route_contexts(api.app.router.routes)
        if isinstance(c.route, APIWebSocketRoute)
    }
    assert ws == set(WS_POLICY)


async def test_role_dependencies_match_the_policy(api: Api) -> None:
    expected = {
        ANY: {frozenset({"admin", "analyst"})},
        ADMIN: {frozenset({"admin"})},
    }
    for method, path, route in _routes(api.app):
        policy = POLICY[(method, path)]
        roles = _roles(route)
        if policy == PUBLIC:
            assert not roles, f"{method} {path} is public but has a role check"
        else:
            # Route-level dependencies may repeat the router's; the strictest must be the policy.
            assert expected[policy] <= roles or (
                policy == ANY and roles == expected[ANY]
            ), f"{method} {path}: {roles} != {policy}"
            if policy == ANY:
                assert frozenset({"admin"}) not in roles, f"{method} {path} is admin-only"


async def _request(api: Api, method: str, path: str, headers: dict[str, str]) -> httpx.Response:
    url = path.format(**PARAMS)
    body: dict[str, Any] | None = {} if method in ("POST", "PATCH") else None
    return await api.client.request(method, url, headers=headers, params=QUERY.get(path), json=body)


async def _call(api: Api, method: str, path: str, headers: dict[str, str]) -> int:
    return (await _request(api, method, path, headers)).status_code


async def test_anonymous_callers_get_401_except_on_public_routes(api: Api, users: Users) -> None:
    for (method, path), policy in POLICY.items():
        r = await _request(api, method, path, {})
        if policy == PUBLIC:
            # No auth guard: a public route may answer 401 itself (a refresh without a token,
            # ADR-0014), but never the guard's Bearer challenge, and never 403.
            assert r.status_code != 403, f"{method} {path} -> 403"
            assert "www-authenticate" not in r.headers, f"{method} {path} is behind the auth guard"
        else:
            assert r.status_code == 401, f"{method} {path} -> {r.status_code} (expected 401)"
            assert r.headers.get("www-authenticate") == "Bearer", f"{method} {path}"


async def test_analysts_are_refused_admin_routes_and_admins_are_not(api: Api, users: Users) -> None:
    analyst = await api.headers(users.analyst_email)
    admin = await api.headers(users.admin_email)
    logout = ("POST", "/api/auth/logout")
    for (method, path), policy in POLICY.items():
        if (method, path) == logout or policy == PUBLIC:
            continue
        a = await _call(api, method, path, analyst)
        if policy == ADMIN:
            assert a == 403, f"analyst {method} {path} -> {a}"
        else:
            assert a not in (401, 403), f"analyst {method} {path} -> {a}"
        b = await _call(api, method, path, admin)
        assert b not in (401, 403), f"admin {method} {path} -> {b}"
    # logout last: it ends the session its token belongs to
    assert await _call(api, *logout, analyst) == 204
    assert await _call(api, *logout, admin) == 204


async def test_garbage_and_wrong_scheme_tokens_are_rejected(api: Api, users: Users) -> None:
    for headers in (
        {"Authorization": "Bearer not-a-jwt"},
        {"Authorization": "Basic YWRtaW46YWRtaW4="},
        {"Authorization": "Bearer "},
    ):
        r = await api.client.get("/api/alerts", headers=headers)
        assert r.status_code == 401
