"""Every router the app mounts. A route is reachable only if its router is listed here, and every
router carries an access policy (``app.deps``); the permission-matrix test checks both."""

from __future__ import annotations

from fastapi import APIRouter

from app import live
from app.api import (
    alerts,
    auth,
    blocking,
    components,
    health,
    pcaps,
    sentinel,
    settings,
    traffic,
    users,
    workflow,
)

ROUTERS: list[APIRouter] = [
    health.router,
    auth.router,
    auth.private,
    users.router,
    traffic.drones,
    traffic.messages,
    traffic.stats,
    alerts.alerts,
    alerts.incidents,
    blocking.approvals,
    blocking.blocks,
    blocking.controls,
    workflow.agent,
    sentinel.router,
    workflow.reports,
    settings.settings,
    workflow.audit_log,
    pcaps.router,
    components.components,
    components.demo,
    live.router,  # /ws/live authenticates in the handler (subprotocol token, ADR-0006)
]
