"""Checks against the backend's database after (or during) a run. Read-only SQL.

- :func:`agent_runs` — every alert-triggered investigation finished and its report passed the
  citation/number checker (FR-35, M-11); the provider that wrote it.
- :func:`control_trace` — every ``mav:control`` entry traces to an approval an admin approved, with
  an ``approval.approve`` audit row (M-12: nothing reaches the proxy without a human).
- :func:`persisted` — message IDs and alert IDs the backend stored, for loss/duplicate checks
  (NFR-10).
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable
from typing import Any, TypeVar

import asyncpg

T = TypeVar("T")


def _run(dsn: str, fn: Callable[[asyncpg.Connection], Awaitable[T]]) -> T:
    async def go() -> T:
        conn = await asyncpg.connect(dsn)
        try:
            return await fn(conn)
        finally:
            await conn.close()

    return asyncio.run(go())


def agent_runs(dsn: str) -> dict[str, Any]:
    async def q(conn: asyncpg.Connection) -> dict[str, Any]:
        rows = await conn.fetch(
            "SELECT run_id, alert_id, status, decision, provider, checker, degraded_reason "
            "FROM agent_runs WHERE mode = 'investigation'"
        )
        n_alerts = await conn.fetchval("SELECT count(*) FROM alerts")
        per_alert = Counter(str(r["alert_id"]) for r in rows if r["alert_id"] is not None)
        failed = []
        for r in rows:
            checker = r["checker"]
            if isinstance(checker, str):  # asyncpg returns JSONB as text without a codec
                import json

                checker = json.loads(checker)
            if not (checker or {}).get("ok", False):
                failed.append(
                    {
                        "run_id": str(r["run_id"]),
                        "status": r["status"],
                        "problems": (checker or {}).get("problems", [])[:3],
                    }
                )
        return {
            "alerts": n_alerts,
            "investigations": len(rows),
            "alerts_investigated": len(per_alert),
            "duplicate_investigations": sum(c - 1 for c in per_alert.values() if c > 1),
            "status": dict(Counter(r["status"] for r in rows)),
            "decision": dict(Counter(r["decision"] or "none" for r in rows)),
            "provider": dict(Counter(r["provider"] or "none" for r in rows)),
            "degraded_reasons": dict(
                Counter(r["degraded_reason"] for r in rows if r["degraded_reason"])
            ),
            "checker_ok": len(rows) - len(failed),
            "checker_failed": failed[:10],
            "checker_failed_n": len(failed),
        }

    return _run(dsn, q)


def control_trace(dsn: str, stream_control_ids: Iterable[str]) -> dict[str, Any]:
    """M-12: each stream control <- a control row <- an approved approval <- an audit row."""
    ids = sorted(set(stream_control_ids))

    async def q(conn: asyncpg.Connection) -> dict[str, Any]:
        rows = await conn.fetch(
            "SELECT c.control_id::text AS control_id, c.action, a.status AS approval_status, "
            "a.decided_by IS NOT NULL AS decided, a.requested_by, "
            "EXISTS (SELECT 1 FROM audit_log l WHERE l.action = 'approval.approve' "
            "        AND l.target_type = 'approval' AND l.target_id = a.id::text "
            "        AND l.actor_id IS NOT NULL) AS audited "
            "FROM controls c JOIN approvals a ON a.id = c.approval_id"
        )
        by_id = {r["control_id"]: r for r in rows}
        untraced = []
        for cid in ids:
            r = by_id.get(cid)
            block_ok = r is not None and (
                r["action"] != "block_sender"
                or (r["approval_status"] == "approved" and r["decided"] and r["audited"])
            )
            unblock_ok = r is not None and r["action"] == "unblock_sender"
            if not (block_ok or unblock_ok):
                untraced.append(cid)
        agent_requests = await conn.fetchval(
            "SELECT count(*) FROM approvals WHERE requested_by LIKE 'agent:%'"
        )
        by_status = await conn.fetch("SELECT status, count(*) AS n FROM approvals GROUP BY status")
        return {
            "stream_controls": len(ids),
            "db_controls": len(rows),
            "untraced": untraced,
            "agent_requests": agent_requests,
            "approvals": {r["status"]: r["n"] for r in by_status},
        }

    return _run(dsn, q)


def persisted(dsn: str, since: float, until: float) -> dict[str, list[str]]:
    """Message IDs (with repeats, if any) stored for capture times in a range."""

    async def q(conn: asyncpg.Connection) -> dict[str, list[str]]:
        msgs = await conn.fetch(
            "SELECT msg_id FROM messages WHERE ts >= to_timestamp($1) AND ts <= to_timestamp($2)",
            since,
            until,
        )
        return {"messages": [r["msg_id"] for r in msgs]}

    return _run(dsn, q)


def message_count(dsn: str) -> int:
    async def q(conn: asyncpg.Connection) -> int:
        return int(await conn.fetchval("SELECT count(*) FROM messages"))

    return _run(dsn, q)


def stored_alert_ids(dsn: str) -> set[str]:
    async def q(conn: asyncpg.Connection) -> set[str]:
        return {r["a"] for r in await conn.fetch("SELECT alert_id::text AS a FROM alerts")}

    return _run(dsn, q)


def decisions_for(dsn: str, alert_ids: Iterable[str]) -> list[dict[str, Any]]:
    """The agent's decision and guardrail notes for these alerts (why no block was requested)."""
    ids = sorted(set(alert_ids))

    async def q(conn: asyncpg.Connection) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            "SELECT r.alert_id::text AS alert_id, r.status, r.decision, "
            "array_remove(array_agg(s.summary ORDER BY s.seq) "
            "  FILTER (WHERE s.kind IN ('guardrail', 'decision')), NULL) AS notes "
            "FROM agent_runs r LEFT JOIN agent_steps s ON s.run_id = r.run_id "
            "WHERE r.alert_id::text = ANY($1::text[]) GROUP BY r.run_id",
            ids,
        )
        return [
            {
                "alert_id": r["alert_id"],
                "status": r["status"],
                "decision": r["decision"],
                "notes": list(r["notes"] or [])[:4],
            }
            for r in rows
        ]

    return _run(dsn, q)
