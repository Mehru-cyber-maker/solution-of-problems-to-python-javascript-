"""Admin settings (FR-26, FR-35, US-A4; ADR-0008).

Everyone signed in can read the settings (with each key's type and bounds for the settings page);
only admins change them, several at once, all or none, with a mandatory reason. Every changed key
is audited with its old and new value. Detection settings reach the ML service through a
``mav:settings`` snapshot written right after the change; the agent and the approval workflow read
the database per run / per request. Nothing needs a restart.
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select

from app import audit
from app import settings_registry as reg
from app.api.schemas import (
    SettingChange,
    SettingOut,
    SettingSchema,
    SettingsPatch,
    SettingsPatchOut,
)
from app.convert import dt
from app.db.models import Setting
from app.deps import ADMIN_ONLY, CurrentAdmin, Db, State, analyst_router, client_ip
from app.ratelimit import limit

settings = analyst_router(prefix="/api/settings", tags=["settings"])


def _out(row: Setting) -> SettingOut:
    d = reg.REGISTRY.get(row.key)
    return SettingOut(
        key=row.key,
        value=row.value,
        description=d.description if d else row.description,
        updated_at=row.updated_at.timestamp(),
        updated_by=row.updated_by,
        schema=SettingSchema(**d.schema()) if d else None,
    )


async def _all(db: Any) -> list[SettingOut]:
    rows = (await db.execute(select(Setting).order_by(Setting.key))).scalars()
    return [_out(s) for s in rows]


@settings.get("", response_model=list[SettingOut], summary="Admin settings with their bounds")
async def list_settings(db: Db) -> list[SettingOut]:
    return await _all(db)


@settings.patch(
    "",
    response_model=SettingsPatchOut,
    summary="Change settings (admin, reason required; audited; applied without a restart)",
    dependencies=[Depends(ADMIN_ONLY), Depends(limit("settings"))],
)
async def update_settings(
    body: SettingsPatch, principal: CurrentAdmin, request: Request, state: State
) -> SettingsPatchOut:
    clean, errors = reg.validate_changes(body.values)
    if errors:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=[
                {"loc": ["body", "values", k], "msg": msg, "type": "value_error"}
                for k, msg in sorted(errors.items())
            ],
        )
    now = dt(state.clock())
    changed: list[SettingChange] = []
    async with state.sessions() as db, db.begin():
        rows = {
            s.key: s
            for s in (
                await db.execute(
                    select(Setting).where(Setting.key.in_(list(clean))).with_for_update()
                )
            ).scalars()
        }
        for key in sorted(clean):
            new = clean[key]
            row = rows.get(key)
            if row is None:
                row = Setting(key=key, description=reg.REGISTRY[key].description)
                db.add(row)
                old = None
            else:
                old = row.value
                if old == new and type(old) is type(new):
                    continue  # unchanged: nothing to write or audit
            row.value = new
            row.updated_at = now
            row.updated_by = principal.actor
            changed.append(SettingChange(key=key, old=old, new=new))
            await audit.record(
                db,
                actor=principal.actor,
                actor_id=principal.user_id,
                action="settings.change",
                target_type="setting",
                target_id=key,
                reason=body.reason,
                ip=client_ip(request),
                data={"from": old, "to": new},
            )
        await db.flush()
        out = await _all(db)
    published = False
    if any(c.key in reg.DETECTION_KEYS for c in changed):
        state.settings_dirty = True
        published = await reg.publish_snapshot(state)
    return SettingsPatchOut(changed=changed, settings=out, published=published)
