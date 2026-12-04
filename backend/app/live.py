"""``/ws/live``: messages, alerts and agent steps in one batch frame every 100 ms (FR-30, NFR-7).

One hub per API process:
- a **reader** follows ``mav:messages``, ``mav:alerts`` and ``agent:steps`` with plain ``XREAD``
  (live tail, no consumer group: persistence is the consumers' job) and validates every entry
  against its contract;
- a **ticker** fires every ``WS_BATCH_MS`` on a fixed schedule (no drift) and builds one frame per
  client;
- each client has its own **sender** task and a one-frame mailbox, so a slow socket never delays
  the ticker or other clients.

Backpressure (CLAUDE.md WebSocket contract): when a client's previous frame is still being sent,
that tick's *messages* are dropped for that client and counted; the count is reported in the next
frame's ``dropped``. Alerts and agent steps are never dropped: they wait in the client's backlog and
go out with its next frame. A client that owes more than ``ws_max_backlog`` of them is closed (1013,
"try again later") rather than silently losing any. Messages beyond ``WS_MAX_MESSAGES_PER_BATCH`` in
one tick are dropped (newest kept) and reported the same way.

Authentication (ADR-0006): the access token travels in the WebSocket subprotocol list
(``["dronenet.v1", "bearer.<jwt>"]``), not in the URL, so it never lands in access logs. The
socket is closed with 4401 when the token expires; the client reconnects with a fresh one.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from app.deps import AppState, principal_from_token
from app.security import TokenError, decode_access_token
from dronenet_common import AgentStep, Alert, MavMessage, streams

log = logging.getLogger("backend.live")
router = APIRouter()

SUBPROTOCOL = "dronenet.v1"
TOKEN_PREFIX = "bearer."  # noqa: S105 - a protocol prefix, not a secret
CLOSE_UNAUTHORIZED = 4401
CLOSE_TRY_AGAIN = 1013
READ_BLOCK_MS = 100
READ_COUNT = 5000


@dataclass(eq=False)
class LiveClient:
    ws: Any
    user_id: str
    expires_at: float
    seq: int = 0
    dropped: int = 0
    busy: bool = False
    alerts: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    mailbox: asyncio.Queue[str] = field(default_factory=lambda: asyncio.Queue(maxsize=1))
    sender: asyncio.Task[None] | None = None
    closing: bool = False


class LiveHub:
    def __init__(self, state: AppState) -> None:
        self.state = state
        self.clients: set[LiveClient] = set()
        self.messages: list[str] = []
        self.alerts: list[str] = []
        self.steps: list[str] = []
        self.last_ids: dict[str, str] = {}
        self.ticks = 0

    # ── lifecycle ────────────────────────────────────────────────────────────────
    def start(self) -> list[asyncio.Task[None]]:
        return [
            asyncio.create_task(self._reader(), name="live:reader"),
            asyncio.create_task(self._ticker(), name="live:ticker"),
        ]

    def join(self, ws: Any, user_id: str, expires_at: float) -> LiveClient:
        client = LiveClient(ws=ws, user_id=user_id, expires_at=expires_at)
        client.sender = asyncio.create_task(self._send_loop(client), name="live:sender")
        self.clients.add(client)
        self.state.metrics.ws_clients.set(len(self.clients))
        return client

    def leave(self, client: LiveClient) -> None:
        self.clients.discard(client)
        if client.sender is not None:
            client.sender.cancel()
        self.state.metrics.ws_clients.set(len(self.clients))

    # ── input ────────────────────────────────────────────────────────────────────
    async def _reader(self) -> None:
        redis = self.state.redis
        for stream in (streams.MESSAGES, streams.ALERTS, streams.AGENT_STEPS):
            info = await redis.xinfo_stream(stream) if await redis.exists(stream) else None
            last = info.get("last-generated-id") if info else None
            self.last_ids[stream] = (last.decode() if isinstance(last, bytes) else last) or "0-0"
        backoff = 0.2
        while True:
            try:
                resp = await redis.xread(self.last_ids, count=READ_COUNT, block=READ_BLOCK_MS)
                backoff = 0.2
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("live reader: redis read failed; retrying")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 5.0)
                continue
            for raw_stream, entries in resp or []:
                stream = raw_stream.decode() if isinstance(raw_stream, bytes) else raw_stream
                for raw_id, fields in entries:
                    sid = raw_id.decode() if isinstance(raw_id, bytes) else raw_id
                    self.last_ids[stream] = sid
                    self.ingest(stream, sid, fields)

    def ingest(self, stream: str, sid: str, fields: dict[Any, Any]) -> None:
        """Validate one entry and queue its JSON for the next frame."""
        raw = fields.get(b"data", fields.get("data"))
        if raw is None:
            return
        data = raw.decode() if isinstance(raw, bytes) else raw
        model = {
            streams.MESSAGES: MavMessage,
            streams.ALERTS: Alert,
            streams.AGENT_STEPS: AgentStep,
        }
        try:
            model[stream].model_validate_json(data)
        except (ValidationError, KeyError):
            self.state.metrics.invalid.labels(stream).inc()
            return
        if stream == streams.MESSAGES:
            self.messages.append(f'{{"id":"{sid}","msg":{data}}}')
        elif stream == streams.ALERTS:
            self.alerts.append(data)
        else:
            self.steps.append(data)

    # ── output ───────────────────────────────────────────────────────────────────
    async def _ticker(self) -> None:
        loop = asyncio.get_running_loop()
        period = self.state.cfg.ws_batch_ms / 1000
        next_at = loop.time() + period
        while True:
            await asyncio.sleep(max(0.0, next_at - loop.time()))
            self.tick()
            next_at += period
            if next_at < loop.time():  # fell behind (e.g. a GC pause): resync, don't burst
                next_at = loop.time() + period

    def tick(self) -> None:
        self.ticks += 1
        msgs, self.messages = self.messages, []
        alerts, self.alerts = self.alerts, []
        steps, self.steps = self.steps, []
        cap = self.state.cfg.ws_max_messages_per_batch
        overflow = max(0, len(msgs) - cap)
        if overflow:
            msgs = msgs[-cap:]
        msgs_json = "[" + ",".join(msgs) + "]"
        now = self.state.clock()
        max_backlog = self.state.cfg.ws_max_backlog
        metrics = self.state.metrics
        for c in list(self.clients):
            if c.closing:
                continue
            if now >= c.expires_at:
                self._close(c, CLOSE_UNAUTHORIZED, "token expired", "token_expired")
                continue
            c.alerts += alerts
            c.steps += steps
            if len(c.alerts) + len(c.steps) > max_backlog:
                self._close(c, CLOSE_TRY_AGAIN, "client too slow", "backlog")
                continue
            if c.busy:
                c.dropped += len(msgs) + overflow
                metrics.ws_dropped.inc(len(msgs) + overflow)
                continue
            c.seq += 1
            dropped = c.dropped + overflow
            if overflow:
                metrics.ws_dropped.inc(overflow)
            frame = (
                f'{{"type":"batch","seq":{c.seq},"messages":{msgs_json},'
                f'"alerts":[{",".join(c.alerts)}],"agent_steps":[{",".join(c.steps)}],'
                f'"dropped":{dropped}}}'
            )
            c.dropped = 0
            c.alerts = []
            c.steps = []
            c.busy = True
            c.mailbox.put_nowait(frame)

    async def _send_loop(self, c: LiveClient) -> None:
        try:
            while True:
                frame = await c.mailbox.get()
                await c.ws.send_text(frame)
                c.busy = False
                self.state.metrics.ws_frames.inc()
        except asyncio.CancelledError:
            raise
        except Exception:  # the socket went away; the endpoint's receive loop cleans up
            c.closing = True

    def _close(self, c: LiveClient, code: int, reason: str, label: str) -> None:
        c.closing = True
        self.state.metrics.ws_disconnects.labels(label).inc()
        log.info("closing live client", extra={"user_id": c.user_id, "reason": reason})

        async def close() -> None:
            with contextlib.suppress(Exception):
                await c.ws.close(code=code, reason=reason)

        asyncio.get_running_loop().create_task(close())


@router.websocket("/ws/live")
async def ws_live(websocket: WebSocket) -> None:
    state: AppState = websocket.app.state.sentinel
    offered = list(websocket.scope.get("subprotocols") or [])
    token = next((p[len(TOKEN_PREFIX) :] for p in offered if p.startswith(TOKEN_PREFIX)), None)
    if token is None or SUBPROTOCOL not in offered:
        await websocket.close(code=CLOSE_UNAUTHORIZED, reason="missing token")
        return
    try:
        claims = decode_access_token(state.cfg.jwt_secret, token, now=state.clock())
        async with state.sessions() as db:
            principal = await principal_from_token(db, state, token)
    except (TokenError, HTTPException):
        await websocket.close(code=CLOSE_UNAUTHORIZED, reason="invalid token")
        return
    hub: LiveHub | None = state.hub
    if hub is None:
        await websocket.close(code=CLOSE_TRY_AGAIN, reason="live feed disabled")
        return
    await websocket.accept(subprotocol=SUBPROTOCOL)
    client = hub.join(websocket, str(principal.user_id), claims.expires_at)
    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                break
    except WebSocketDisconnect:
        pass
    finally:
        hub.leave(client)
