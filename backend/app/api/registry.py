"""Every router the app mounts. A route is reachable only if its router is listed here, and every
router carries an access policy (``app.deps``); the permission-matrix test checks both."""

from __future__ import annotations

from fastapi import APIRouter

from app import live
from app.api import alerts, auth, health, pcaps, sentinel, traffic, users, workflow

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
    workflow.approvals,
    workflow.controls,
    workflow.agent,
    sentinel.router,
    workflow.reports,
    workflow.settings,
    workflow.audit_log,
    pcaps.router,
    live.router,  # /ws/live authenticates in the handler (subprotocol token, ADR-0006)
]
