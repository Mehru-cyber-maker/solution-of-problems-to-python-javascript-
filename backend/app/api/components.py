"""Drone Anatomy API (ADR-0015, docs/drone-anatomy.md): the component catalogue with live risk,
detection metrics from the deployed model's evaluation, SHAP grouped by component, and the
admin-only "Run demo" for catalogued scenarios.

Everything static comes from ``dronenet_common/components.yaml`` (validated at load); every
number comes from the alerts table or the model bundle's ``evaluation.json`` - never from code.
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select

from app import components as comp
from app.api.schemas import (
    ComponentDetail,
    ComponentOut,
    ComponentShap,
    DemoRunIn,
    DemoRunOut,
    DemoScenarioOut,
)
from app.convert import alert_out
from app.db.models import Alert
from app.demo import DemoBusyError, DemoRunner, ScenarioUnavailableError
from app.deps import ADMIN_ONLY, AppState, CurrentAdmin, Db, State, analyst_router, client_ip
from dronenet_common.catalogue import Catalogue, load_catalogue, scenario_id

components = analyst_router(prefix="/api/components", tags=["components"])
demo = analyst_router(prefix="/api/demo", tags=["demo"])

RECENT_ALERTS = 10


def _catalogue() -> Catalogue:
    return load_catalogue()


def _component_or_404(cat: Catalogue, component_id: str) -> Any:
    c = cat.get(component_id)
    if c is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown component")
    return c


async def _active_alerts(db: Any, component_id: str | None = None) -> list[Alert]:
    q = select(Alert).where(Alert.status.in_(comp.ACTIVE_STATUSES))
    if component_id is not None:
        q = q.where(Alert.affected_components.any(component_id))
    return list((await db.execute(q)).scalars())


@components.get("", response_model=list[ComponentOut], summary="Components with live risk")
async def list_components(db: Db) -> list[dict[str, Any]]:
    cat = _catalogue()
    risk = comp.live_risk(cat, await _active_alerts(db))
    return [{"component": c, "risk": risk[c.id].as_dict()} for c in cat]


@components.get(
    "/{component_id}",
    response_model=ComponentDetail,
    summary="One component: threats, live risk, detection metrics, recent alerts",
)
async def get_component(component_id: str, db: Db, state: State) -> dict[str, Any]:
    cat = _catalogue()
    c = _component_or_404(cat, component_id)
    risk = comp.live_risk(cat, await _active_alerts(db, component_id))[component_id]
    recent = (
        await db.execute(
            select(Alert)
            .where(Alert.affected_components.any(component_id))
            .order_by(Alert.ts.desc(), Alert.alert_id)
            .limit(RECENT_ALERTS)
        )
    ).scalars()
    evaluation = comp.load_evaluation(state.cfg.ml_model_dir)
    return {
        "component": c,
        "risk": risk.as_dict(),
        "metrics": comp.component_metrics(cat, component_id, evaluation),
        "recent_alerts": [alert_out(a) for a in recent],
    }


@components.get(
    "/{component_id}/shap",
    response_model=ComponentShap,
    summary="Global SHAP of the deployed model, grouped by component",
)
async def get_component_shap(component_id: str, state: State) -> dict[str, Any]:
    cat = _catalogue()
    _component_or_404(cat, component_id)
    return comp.component_shap(cat, component_id, comp.load_evaluation(state.cfg.ml_model_dir))


# ── demo ─────────────────────────────────────────────────────────────────────────────────────
def _require_demo_mode(state: AppState) -> None:
    if not state.cfg.demo_mode:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "demo mode is off")


def _runner(state: AppState) -> DemoRunner:
    if state.demo is None:
        state.demo = DemoRunner(state.cfg, state.sessions, state.clock)
    return state.demo


def _scenarios(cat: Catalogue) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for c, t in cat.threats():
        if not t.simulated or t.scenario is None or t.attack_type is None:
            continue
        e = out.setdefault(
            scenario_id(t.scenario),
            {
                "scenario_id": scenario_id(t.scenario),
                "scenario": t.scenario,
                "attack_type": t.attack_type,
                "threat_ids": [],
                "component_ids": [],
            },
        )
        e["threat_ids"].append(t.threat_id)
        if c.id not in e["component_ids"]:
            e["component_ids"].append(c.id)
    return out


@demo.get(
    "/scenarios",
    response_model=list[DemoScenarioOut],
    summary="Scenarios the demo may run (the catalogue's simulated threats)",
)
async def list_demo_scenarios(state: State) -> list[dict[str, Any]]:
    _require_demo_mode(state)
    return list(_scenarios(_catalogue()).values())


@demo.get(
    "/runs/current",
    response_model=DemoRunOut | None,
    summary="The current or last demo run (null if none since start-up)",
)
async def current_demo_run(state: State) -> dict[str, Any] | None:
    _require_demo_mode(state)
    run = state.demo.current if state.demo is not None else None
    return run.as_dict() if run is not None else None


@demo.post(
    "/scenarios/{scenario_id}/run",
    response_model=DemoRunOut,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Run a catalogued scenario against the local simulation (admin; audited)",
    dependencies=[Depends(ADMIN_ONLY)],
    responses={409: {"description": "a demo run is already in progress"}},
)
async def run_demo_scenario(
    scenario_id: str,
    principal: CurrentAdmin,
    request: Request,
    state: State,
    body: DemoRunIn | None = None,
) -> dict[str, Any]:
    _require_demo_mode(state)
    entry = _scenarios(_catalogue()).get(scenario_id)
    if entry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not a catalogued demo scenario")
    reason = (body or DemoRunIn()).reason
    try:
        run = await _runner(state).start(
            scenario_id,
            entry["scenario"],
            actor=principal.actor,
            actor_id=principal.user_id,
            reason=reason,
            ip=client_ip(request),
            audit_data={
                "threat_ids": entry["threat_ids"],
                "component_ids": entry["component_ids"],
            },
        )
    except DemoBusyError:
        raise HTTPException(status.HTTP_409_CONFLICT, "a demo run is already in progress") from None
    except ScenarioUnavailableError:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "scenario file not available on this server"
        ) from None
    return run.as_dict()


__all__ = ["components", "demo"]
