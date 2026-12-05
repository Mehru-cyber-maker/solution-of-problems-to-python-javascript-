"""Redis stream consumers that persist ``mav:messages``, ``mav:alerts`` and ``agent:steps``.

At-least-once and idempotent (NFR-10):
- consumer group ``backend`` created at ID ``0``, so entries published before the backend started
  are still persisted;
- each consumer first re-reads its own pending entries (delivered before a crash, never acked);
- a batch is written in one transaction and acknowledged (``XACK``) only after the commit;
- writes are idempotent: messages and agent steps ``ON CONFLICT DO NOTHING`` on their IDs, alerts
  are upserted by ``alert_id`` and merge evidence (ADR-0004: ML re-publishes a growing alert);
- an entry that violates its contract is logged, counted and acknowledged (a poison entry must not
  block the stream); a database error leaves the batch pending and retries with backoff;
- a batch that keeps failing (``POISON_AFTER`` tries) is retried one entry at a time; an entry
  that still fails while the database answers is dead-lettered (logged with its stream ID, counted,
  acknowledged), so one bad row can never stall persistence. While the database is down nothing is
  dead-lettered: the batch just waits;
- the consumer group is (re)created inside the retry loop, so a backend that starts before Redis,
  or a Redis restart that lost the group (``NOGROUP``), heals by itself.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.convert import agent_step_row, dt, message_row
from app.db.models import AgentStepRow, Drone, Message
from app.deps import AppState
from dronenet_common import AgentStep, Alert, Contract, MavMessage, streams

log = logging.getLogger("backend.consumers")

Entry = tuple[str, Any]  # (stream id, decoded contract)
Handler = Callable[[AsyncSession, Sequence[Entry]], Awaitable[None]]

MAX_BACKOFF_S = 5.0
POISON_AFTER = 3  # failed tries of one pending batch before it is split entry by entry


def _sid(raw: bytes | str) -> str:
    return raw.decode() if isinstance(raw, bytes) else raw


class StreamConsumer:
    def __init__(
        self,
        state: AppState,
        stream: str,
        model: type[Contract],
        handler: Handler,
        *,
        group: str | None = None,
    ) -> None:
        self.state = state
        self.stream = stream
        self.model = model
        self.handler = handler
        self.group = group or state.cfg.consumer_group
        self.consumer = state.cfg.consumer_name
        # The entries the last run_once committed (dead-lettered ones excluded), for subclasses
        # that act after the commit (the agent's alert trigger).
        self.committed: list[Entry] = []

    async def ensure_group(self) -> None:
        try:
            await self.state.redis.xgroup_create(self.stream, self.group, id="0", mkstream=True)
        except Exception as exc:  # redis.ResponseError
            if "BUSYGROUP" not in str(exc):
                raise

    async def run(self) -> None:
        need_group = True
        pending = True
        failures = 0
        backoff = 0.2
        while True:
            try:
                if need_group:
                    await self.ensure_group()
                    need_group = False
                n = await self.run_once(pending=pending, isolate=failures >= POISON_AFTER)
                if pending and n == 0:
                    pending = False  # own backlog drained: switch to new entries
                failures = 0
                backoff = 0.2
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.state.metrics.consumer_errors.labels(self.stream).inc()
                log.exception("consumer batch failed; will retry", extra={"stream": self.stream})
                if "NOGROUP" in str(exc):  # Redis restarted without its data: recreate the group
                    need_group = True
                pending = True  # the failed batch is still pending for this consumer
                failures += 1
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF_S)

    async def _database_up(self) -> bool:
        try:
            async with self.state.sessions() as db:
                await db.execute(text("SELECT 1"))
        except Exception:
            return False
        return True

    async def _persist_one_by_one(self, valid: list[Entry]) -> list[Entry]:
        """Write each entry in its own transaction; the entries that were dead-lettered."""
        dead: list[Entry] = []
        for entry in valid:
            try:
                async with self.state.sessions() as db, db.begin():
                    await self.handler(db, [entry])
            except Exception as exc:
                if not await self._database_up():
                    raise  # an outage, not a bad entry: keep everything pending
                dead.append(entry)
                self.state.metrics.dead_lettered.labels(self.stream).inc()
                log.error(
                    "dead-lettering an entry the database keeps refusing",
                    extra={"stream": self.stream, "stream_id": entry[0], "error": str(exc)[:300]},
                )
        return dead

    async def run_once(self, *, pending: bool = False, isolate: bool = False) -> int:
        """Read, persist and ack one batch; returns the number of entries handled.

        ``isolate`` writes the entries one by one and dead-letters any the database refuses.
        """
        cfg = self.state.cfg
        resp = await self.state.redis.xreadgroup(
            self.group,
            self.consumer,
            {self.stream: "0" if pending else ">"},
            count=cfg.consumer_batch,
            block=None if pending else cfg.consumer_block_ms,
        )
        self.committed = []
        entries = [(_sid(i), f) for _s, batch in (resp or []) for i, f in batch if f]
        if not entries:
            return 0
        valid: list[Entry] = []
        for sid, fields in entries:
            try:
                valid.append((sid, streams.decode_entry(self.model, fields)))
            except (ValidationError, ValueError) as exc:
                self.state.metrics.invalid.labels(self.stream).inc()
                log.warning(
                    "dropping entry that violates its contract",
                    extra={"stream": self.stream, "stream_id": sid, "error": str(exc)[:300]},
                )
        start = time.perf_counter()
        if valid and isolate:
            dead = {sid for sid, _ in await self._persist_one_by_one(valid)}
            valid = [e for e in valid if e[0] not in dead]
        elif valid:
            async with self.state.sessions() as db, db.begin():
                await self.handler(db, valid)
        elapsed = time.perf_counter() - start
        self.committed = valid
        await self.state.redis.xack(self.stream, self.group, *[sid for sid, _ in entries])
        self.state.metrics.persisted.labels(self.stream).inc(len(valid))
        self.state.metrics.persist_latency.labels(self.stream).observe(elapsed)
        if valid:
            newest = max(getattr(c, "ts", 0.0) for _, c in valid)
            log.info(
                "persisted",
                extra={
                    "stream": self.stream,
                    "n": len(valid),
                    "write_ms": round(elapsed * 1000, 2),
                    # capture/creation time of the newest entry -> committed (per-hop latency)
                    "latency_ms": round((time.time() - newest) * 1000, 1),
                },
            )
        return len(entries)


# ── handlers ────────────────────────────────────────────────────────────────────
async def persist_messages(db: AsyncSession, entries: Sequence[Entry]) -> None:
    rows = [message_row(sid, msg) for sid, msg in entries]
    await db.execute(insert(Message).on_conflict_do_nothing(), rows)
    seen: dict[int, tuple[float, float]] = {}
    for _, msg in entries:
        lo, hi = seen.get(msg.drone_id, (msg.ts, msg.ts))
        seen[msg.drone_id] = (min(lo, msg.ts), max(hi, msg.ts))
    drones = [
        {"drone_id": d, "name": f"drone-{d}", "first_seen": dt(lo), "last_seen": dt(hi)}
        for d, (lo, hi) in sorted(seen.items())
    ]
    stmt = insert(Drone)
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=[Drone.drone_id],
            set_={
                "first_seen": func.least(Drone.first_seen, stmt.excluded.first_seen),
                "last_seen": func.greatest(Drone.last_seen, stmt.excluded.last_seen),
            },
        ),
        drones,
    )


UPSERT_ALERT = text("""
    INSERT INTO alerts (alert_id, ts, drone_id, attack_type, score, evidence_msg_ids,
                        shap_top_features, model_version, affected_components, status)
    VALUES (:alert_id, :ts, :drone_id, :attack_type, :score, :evidence_msg_ids,
            CAST(:shap AS jsonb), :model_version, :affected_components, :status)
    ON CONFLICT (alert_id) DO UPDATE SET
        ts = LEAST(alerts.ts, EXCLUDED.ts),
        score = GREATEST(alerts.score, EXCLUDED.score),
        evidence_msg_ids = alerts.evidence_msg_ids || ARRAY(
            SELECT e FROM unnest(EXCLUDED.evidence_msg_ids) WITH ORDINALITY AS t(e, i)
            WHERE e <> ALL (alerts.evidence_msg_ids) ORDER BY i),
        affected_components = alerts.affected_components || ARRAY(
            SELECT c FROM unnest(EXCLUDED.affected_components) WITH ORDINALITY AS t(c, i)
            WHERE c <> ALL (alerts.affected_components) ORDER BY i),
        shap_top_features = EXCLUDED.shap_top_features,
        model_version = EXCLUDED.model_version,
        updated_at = now(),
        updates = alerts.updates + 1
    -- a redelivered entry that adds nothing is a no-op (idempotent)
    WHERE NOT (EXCLUDED.evidence_msg_ids <@ alerts.evidence_msg_ids)
       OR NOT (EXCLUDED.affected_components <@ alerts.affected_components)
       OR EXCLUDED.score > alerts.score
       OR EXCLUDED.model_version <> alerts.model_version
    """)


def make_alert_handler(state: AppState) -> Handler:
    async def persist_alerts(db: AsyncSession, entries: Sequence[Entry]) -> None:
        # One statement per alert: the same alert_id can appear twice in a batch.
        for _, alert in entries:
            a: Alert = alert
            await db.execute(
                UPSERT_ALERT,
                {
                    "alert_id": a.alert_id,
                    "ts": dt(a.ts),
                    "drone_id": a.drone_id,
                    "attack_type": a.attack_type.value,
                    "score": a.score,
                    "evidence_msg_ids": list(a.evidence_msg_ids),
                    "shap": json.dumps([list(p) for p in a.shap_top_features]),
                    "model_version": a.model_version,
                    "affected_components": list(a.affected_components),
                    # Status is owned by the backend after the first insert (it is not updated).
                    "status": a.status.value,
                },
            )
            state.metrics.alerts_by_type.labels(a.attack_type.value).inc()

    return persist_alerts


async def persist_agent_steps(db: AsyncSession, entries: Sequence[Entry]) -> None:
    rows = [agent_step_row(sid, step) for sid, step in entries]
    await db.execute(insert(AgentStepRow).on_conflict_do_nothing(), rows)


def start_consumers(state: AppState) -> list[asyncio.Task[None]]:
    consumers = [
        StreamConsumer(state, streams.MESSAGES, MavMessage, persist_messages),
        StreamConsumer(state, streams.ALERTS, Alert, make_alert_handler(state)),
        StreamConsumer(state, streams.AGENT_STEPS, AgentStep, persist_agent_steps),
    ]
    return [asyncio.create_task(c.run(), name=f"consumer:{c.stream}") for c in consumers]
