"""Helpers for the approval / block / settings tests: an alert whose evidence names an attacker."""

from __future__ import annotations

import json
import uuid
from typing import Any

from app.convert import dt
from dronenet_common import Alert, Control, MavMessage, streams
from dronenet_common.schemas import validate
from tests.conftest import T0, Api
from tests.factories import make_alert, make_message, persist

ATTACKER = {"src_ip": "127.0.0.1", "src_port": 14999, "sys_id": 42}
GCS = {"src_ip": "127.0.0.1", "src_port": 14550, "sys_id": 255}
REASON = "Unsigned commands from an unknown sender; confirmed in the evidence."
_seq = iter(range(1, 10**9))


def _sid(ts: float) -> str:
    return f"{int(ts * 1000)}-{next(_seq)}"


def messages(sender: dict[str, Any], n: int, *, t0: float = T0 - 5.0, **changes: Any):  # type: ignore[no-untyped-def]
    out: list[tuple[str, MavMessage]] = []
    for i in range(n):
        ts = t0 + i * 0.1
        out.append((_sid(ts), make_message("0-0", ts, **sender, **changes)))
    return out


async def seed_alert(
    api: Api,
    *,
    attacker: dict[str, Any] | None = None,
    n_attacker: int = 3,
    n_gcs: int = 1,
    **alert_changes: Any,
) -> Alert:
    """Messages from ``attacker`` (default ATTACKER) and the GCS, and an open alert citing them."""
    sender = attacker or ATTACKER
    bad = messages(sender, n_attacker)
    good = messages(GCS, n_gcs, t0=T0 - 4.95, msg_type="HEARTBEAT", msg_id=0, payload={"type": 6})
    await persist(api.state, messages=[*bad, *good])
    alert = make_alert([sid for sid, _ in [*good, *bad]], ts=T0 - 4.0, **alert_changes)
    await persist(api.state, alerts=[alert])
    return alert


async def request_block(api: Api, headers: dict[str, str], alert_id: Any, reason: str = REASON):  # type: ignore[no-untyped-def]
    return await api.client.post(
        "/api/approvals", json={"alert_id": str(alert_id), "reason": reason}, headers=headers
    )


async def pending(api: Api, headers: dict[str, str], alert: Alert) -> dict[str, Any]:
    r = await request_block(api, headers, alert.alert_id)
    assert r.status_code == 200, r.text
    return r.json()["approval"]  # type: ignore[no-any-return]


async def approve(api: Api, headers: dict[str, str], approval_id: Any, reason: str = REASON):  # type: ignore[no-untyped-def]
    return await api.client.post(
        f"/api/approvals/{approval_id}/approve", json={"reason": reason}, headers=headers
    )


async def reject(api: Api, headers: dict[str, str], approval_id: Any, **body: Any):  # type: ignore[no-untyped-def]
    return await api.client.post(
        f"/api/approvals/{approval_id}/reject",
        json={"reason": REASON} | body,
        headers=headers,
    )


async def control_entries(redis: Any) -> list[tuple[str, Control]]:
    """Every mav:control entry, validated against the JSON Schema and the model."""
    out = []
    for sid, fields in await redis.xrange(streams.CONTROL):
        raw = fields[b"data"] if b"data" in fields else fields["data"]
        validate("control", json.loads(raw))
        out.append(
            (sid.decode() if isinstance(sid, bytes) else sid, streams.decode_entry(Control, fields))
        )
    return out


async def audit_rows(pg: Any, action: str) -> list[dict[str, Any]]:
    """Audit rows for ``action`` as dicts, with ``data`` decoded from JSON."""
    rows = await pg.fetch("SELECT * FROM audit_log WHERE action = $1 ORDER BY id", action)
    out = []
    for r in rows:
        d = dict(r)
        d["data"] = json.loads(d["data"]) if isinstance(d["data"], str) else d["data"]
        out.append(d)
    return out


class DownRedis:
    """A Redis that is unreachable: every write fails."""

    async def xadd(self, *args: Any, **kwargs: Any) -> str:
        raise ConnectionError("redis is down")


async def insert_agent_approval(
    pg: Any, alert: Alert, requested_by: str, *, minutes: int = 15
) -> uuid.UUID:
    """A pending approval as the agent's block_sender tool writes it."""
    aid = uuid.uuid4()
    await pg.execute(
        "INSERT INTO approvals (id, alert_id, action, target, evidence_msg_ids, status, "
        "requested_by, request_reason, created_at, expires_at) VALUES "
        "($1, $2, 'block_sender', $3::jsonb, $4, 'pending', $5, 'agent says block', $6, $7)",
        aid,
        alert.alert_id,
        json.dumps(ATTACKER),
        list(alert.evidence_msg_ids),
        requested_by,
        dt(T0),
        dt(T0 + minutes * 60),
    )
    return aid
