"""What the harness watches: the Redis streams (as ``admin``), the REST API and ``/ws/live``.

- :class:`Streams` reads ``mav:labels``, ``mav:alerts``, ``mav:messages`` and ``mav:control``.
  Stream entry IDs are Redis's own millisecond clock: "alert published at" is the entry ID's time.
- :class:`Api` logs in as the admin and approves agent block requests (the human in the loop).
- :class:`WsClients` keeps WebSocket clients on ``/ws/live`` in a background thread and records,
  per client, when each alert first arrived, every frame's arrival time and the ``dropped`` counts.
  A slow client reads only a few KB/s through a tiny socket buffer (like the Phase 4 load test),
  so the server's back-pressure path is exercised. Clients reconnect with a fresh token when the
  15-minute access token expires.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import socket
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import httpx
import redis
import websockets
from websockets.client import ClientProtocol
from websockets.frames import Frame, Opcode
from websockets.typing import Subprotocol
from websockets.uri import parse_uri

from dronenet_common import Alert, Control, Label, MavMessage, streams

log = logging.getLogger("e2e.observe")

SUBPROTOCOL = "dronenet.v1"
SLOW_READ_BYTES = 2048


def stream_time(entry_id: str | bytes) -> float:
    sid = entry_id.decode() if isinstance(entry_id, bytes) else entry_id
    return int(sid.split("-")[0]) / 1000


def _sid(entry_id: str | bytes) -> str:
    return entry_id.decode() if isinstance(entry_id, bytes) else entry_id


# ── streams ──────────────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class AlertEntry:
    entry_id: str
    published: float  # Redis time of this publication
    alert: Alert


@dataclass
class Streams:
    url: str
    client: redis.Redis = field(init=False)

    def __post_init__(self) -> None:
        self.client = redis.Redis.from_url(self.url)

    def close(self) -> None:
        self.client.close()

    def _all(self, stream: str, start: str = "-") -> list[tuple[str, dict[bytes, bytes]]]:
        out: list[tuple[str, dict[bytes, bytes]]] = []
        cursor = start
        while True:
            batch = self.client.xrange(stream, min=cursor, max="+", count=5000)
            if not batch:
                return out
            for sid, fields in batch:
                out.append((_sid(sid), fields))
            last = _sid(batch[-1][0])
            ms, seq = last.split("-")
            cursor = f"{ms}-{int(seq) + 1}"

    def labels(self) -> list[Label]:
        return [streams.decode_entry(Label, f) for _, f in self._all(streams.LABELS)]

    def alerts(self, since: str = "-") -> list[AlertEntry]:
        out = []
        for sid, fields in self._all(streams.ALERTS, since):
            out.append(AlertEntry(sid, stream_time(sid), streams.decode_entry(Alert, fields)))
        return out

    def controls(self) -> list[tuple[str, Control]]:
        return [(sid, streams.decode_entry(Control, f)) for sid, f in self._all(streams.CONTROL)]

    def messages(self, ids: Iterable[str]) -> dict[str, MavMessage]:
        """Look up ``mav:messages`` entries by ID (pipelined)."""
        wanted = sorted(set(ids))
        out: dict[str, MavMessage] = {}
        for i in range(0, len(wanted), 500):
            chunk = wanted[i : i + 500]
            pipe = self.client.pipeline(transaction=False)
            for mid in chunk:
                pipe.xrange(streams.MESSAGES, min=mid, max=mid, count=1)
            for mid, res in zip(chunk, pipe.execute(), strict=True):
                if res:
                    out[mid] = streams.decode_entry(MavMessage, res[0][1])
        return out

    def message_ids_between(self, start_ms: int, end_ms: int) -> list[str]:
        ids: list[str] = []
        cursor = f"{start_ms}-0"
        while True:
            batch = self.client.xrange(streams.MESSAGES, min=cursor, max=str(end_ms), count=5000)
            if not batch:
                return ids
            ids += [_sid(s) for s, _ in batch]
            ms, seq = ids[-1].split("-")
            cursor = f"{ms}-{int(seq) + 1}"

    def capture_lag_ms(self, ids: Iterable[str]) -> list[float]:
        """Capture (``ts``) -> entry on ``mav:messages`` (the sensor's decode + publish hop)."""
        msgs = self.messages(ids)
        return [(stream_time(mid) - m.ts) * 1000 for mid, m in msgs.items()]


# ── REST ─────────────────────────────────────────────────────────────────────────────────────────
@dataclass
class Api:
    base_url: str
    email: str
    password: str
    client: httpx.Client = field(init=False)
    _token: str = ""
    _token_at: float = 0.0
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        self.client = httpx.Client(base_url=self.base_url, timeout=15)

    def close(self) -> None:
        self.client.close()

    def token(self) -> str:
        with self._lock:  # WebSocket clients ask from worker threads; log in once
            return self._fresh_token()

    def _fresh_token(self) -> str:
        if not self._token or time.time() - self._token_at > 600:  # access tokens live 15 min
            r = self.client.post(
                "/api/auth/login", json={"email": self.email, "password": self.password}
            )
            r.raise_for_status()
            self._token, self._token_at = str(r.json()["access_token"]), time.time()
        return self._token

    def _h(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token()}"}

    def pending_approvals(self) -> list[dict[str, Any]]:
        r = self.client.get(
            "/api/approvals", params={"status": "pending", "limit": 200}, headers=self._h()
        )
        r.raise_for_status()
        return list(r.json()["items"])

    def approve(self, approval_id: str, reason: str) -> dict[str, Any]:
        r = self.client.post(
            f"/api/approvals/{approval_id}/approve", json={"reason": reason}, headers=self._h()
        )
        r.raise_for_status()
        return dict(r.json())


# ── WebSocket ────────────────────────────────────────────────────────────────────────────────────
@dataclass
class ClientLog:
    name: str
    slow: bool
    arrivals: list[float] = field(default_factory=list)  # wall time of every frame
    alerts: dict[str, float] = field(default_factory=dict)  # alert_id -> first arrival (wall)
    frames: int = 0
    messages: int = 0
    dropped: int = 0
    reconnects: int = 0
    errors: list[str] = field(default_factory=list)

    def record(self, text: str) -> None:
        now = time.time()
        frame = json.loads(text)
        self.arrivals.append(now)
        self.frames += 1
        self.messages += len(frame.get("messages", []))
        self.dropped += int(frame.get("dropped", 0))
        for a in frame.get("alerts", []):
            self.alerts.setdefault(str(a["alert_id"]), now)


@dataclass
class WsClients:
    """Background WebSocket clients. ``add`` more at any time; ``stop`` closes them all."""

    ws_url: str
    api: Api
    logs: list[ClientLog] = field(default_factory=list)
    _loop: asyncio.AbstractEventLoop | None = None
    _thread: threading.Thread | None = None
    _tasks: list[asyncio.Future[Any]] = field(default_factory=list)

    def start(self) -> None:
        ready = threading.Event()

        def run() -> None:
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            ready.set()
            self._loop.run_forever()

        self._thread = threading.Thread(target=run, name="ws-clients", daemon=True)
        self._thread.start()
        ready.wait(5)

    def add(self, name: str, *, slow: bool = False) -> ClientLog:
        assert self._loop is not None  # noqa: S101 - start() first
        entry = ClientLog(name, slow)
        self.logs.append(entry)
        coro = self._slow(entry) if slow else self._fast(entry)
        self._tasks.append(asyncio.run_coroutine_threadsafe(coro, self._loop))
        return entry

    def remove_all_but(self, keep: ClientLog) -> None:
        """Stop the extra clients (load phase) and keep the long-running monitor."""
        for log_, task in zip(list(self.logs), list(self._tasks), strict=True):
            if log_ is not keep:
                task.cancel()
        self._tasks = [t for lg, t in zip(self.logs, self._tasks, strict=True) if lg is keep]

    def stop(self) -> None:
        if self._loop is None:
            return
        loop = self._loop

        async def shutdown() -> None:
            me = asyncio.current_task()
            pending = [t for t in asyncio.all_tasks() if t is not me]
            for t in pending:
                t.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

        with contextlib.suppress(Exception):
            asyncio.run_coroutine_threadsafe(shutdown(), loop).result(10)
        loop.call_soon_threadsafe(loop.stop)
        if self._thread:
            self._thread.join(10)

    async def _fast(self, entry: ClientLog) -> None:
        while True:
            try:
                token = await asyncio.to_thread(self.api.token)
                async with websockets.connect(
                    self.ws_url,
                    subprotocols=[Subprotocol(SUBPROTOCOL), Subprotocol(f"bearer.{token}")],
                    max_size=None,
                    open_timeout=10,
                ) as ws:
                    async for raw in ws:
                        entry.record(raw if isinstance(raw, str) else raw.decode())
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # backend restart, token expiry: reconnect
                entry.errors.append(f"{time.time():.3f} {type(exc).__name__}: {exc}"[:200])
            entry.reconnects += 1
            await asyncio.sleep(0.5)

    async def _slow(self, entry: ClientLog) -> None:
        """Reads at most ``SLOW_READ_BYTES`` per 100 ms through a 4 KB socket buffer."""
        host, port = self.ws_url.split("//", 1)[1].split("/", 1)[0].split(":")
        token = await asyncio.to_thread(self.api.token)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        sock.setblocking(False)
        loop = asyncio.get_running_loop()
        try:
            await loop.sock_connect(sock, (host, int(port)))
            reader, writer = await asyncio.open_connection(sock=sock, limit=SLOW_READ_BYTES)
            proto = ClientProtocol(
                parse_uri(self.ws_url),
                subprotocols=[Subprotocol(SUBPROTOCOL), Subprotocol(f"bearer.{token}")],
                max_size=None,
            )
            proto.send_request(proto.connect())
            while True:
                for data in proto.data_to_send():
                    writer.write(data)
                await writer.drain()
                chunk = await reader.read(SLOW_READ_BYTES)
                if not chunk:
                    return
                proto.receive_data(chunk)
                for event in proto.events_received():
                    if isinstance(event, Frame) and event.opcode is Opcode.TEXT:
                        entry.record(event.data.decode())
                await asyncio.sleep(0.1)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            entry.errors.append(f"{type(exc).__name__}: {exc}"[:200])
        finally:
            with contextlib.suppress(OSError):
                sock.close()
