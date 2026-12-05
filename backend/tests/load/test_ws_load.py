"""NFR-7 / Phase 4 acceptance: ``/ws/live`` at 1,000 msg/s keeps 100 ms batches and reports drops.

Runs the real app under uvicorn with a real Redis. A producer publishes ``LOAD_RATE`` messages/s to
``mav:messages`` (100 ms chunks, pipelined) plus one alert per second for ``LOAD_DURATION_S``
seconds.
``LOAD_CLIENTS`` WebSocket clients follow ``/ws/live``; one of them is deliberately slow (tiny
receive buffer, reads 64 KB per second) so the server's socket backs up.

Pass criteria:
- fast clients: frame interval p50 within 100 ± 10 ms, p95 ≤ 120 ms, p5 ≥ 80 ms; ``dropped == 0``;
  every published message delivered exactly once, in order;
- slow client: ``dropped > 0`` (reported, not silent);
- every client (the slow one too) receives every alert.

Results are written to ``bench_results/ws_load.json`` (Phase 7 reads them). Opt-in: ``make load``
(``pytest -m load``); excluded from ``make test``.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import os
import platform
import socket
import statistics
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
import websockets
from websockets.client import ClientProtocol
from websockets.frames import Frame, Opcode
from websockets.typing import Subprotocol
from websockets.uri import parse_uri

from app.config import BackendConfig
from app.live import SUBPROTOCOL
from dronenet_common import WsFrame, streams
from tests.conftest import PASSWORD, Users, running_server, with_cfg
from tests.factories import fixture_messages, make_alert

pytestmark = [pytest.mark.load, pytest.mark.integration]

RATE = int(os.environ.get("LOAD_RATE", "1000"))
DURATION_S = float(os.environ.get("LOAD_DURATION_S", "12"))
N_CLIENTS = int(os.environ.get("LOAD_CLIENTS", "10"))
CHUNK_S = 0.1
SLOW_READ_BYTES = 64 * 1024  # per second: ~1/10 of the ~550 KB/s feed
WARMUP_FRAMES = 5  # ignore the first frames (connection set-up, JIT-free but cold caches)
RESULTS = Path(
    os.environ.get(
        "LOAD_RESULTS", Path(__file__).resolve().parents[2] / "bench_results" / "ws_load.json"
    )
)


@dataclass
class ClientLog:
    name: str
    slow: bool
    arrivals: list[float] = field(default_factory=list)
    seqs: list[int] = field(default_factory=list)
    message_ids: list[str] = field(default_factory=list)
    alerts: dict[str, float] = field(default_factory=dict)  # alert_id -> receive time
    dropped: int = 0
    max_frame_bytes: int = 0
    draining: bool = False  # the slow client stops sleeping once the producer is done
    error: str | None = None


def percentile(values: list[float], p: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    k = (len(ordered) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


async def _token(base: str, email: str) -> str:
    async with httpx.AsyncClient(base_url=f"http://{base}") as c:
        r = await c.post("/api/auth/login", json={"email": email, "password": PASSWORD})
        assert r.status_code == 200, r.text
        return str(r.json()["access_token"])


def _record(log: ClientLog, text: str, now: float) -> None:
    frame = json.loads(text)
    if not log.arrivals:
        WsFrame.model_validate(frame)  # the full contract check, once per client
    log.arrivals.append(now)
    log.seqs.append(frame["seq"])
    log.max_frame_bytes = max(log.max_frame_bytes, len(text))
    log.message_ids += [m["id"] for m in frame["messages"]]
    for a in frame["alerts"]:
        log.alerts[a["alert_id"]] = time.time()
    log.dropped += frame["dropped"]


async def _fast_client(
    base: str, token: str, log: ClientLog, ready: asyncio.Event, stop: asyncio.Event
) -> None:
    loop = asyncio.get_running_loop()
    try:
        async with websockets.connect(
            f"ws://{base}/ws/live", subprotocols=[SUBPROTOCOL, f"bearer.{token}"], max_size=None
        ) as ws:
            while not stop.is_set():
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=0.5)
                except TimeoutError:
                    continue
                _record(log, raw if isinstance(raw, str) else raw.decode(), loop.time())
                ready.set()
    except Exception as exc:  # recorded and asserted on, never swallowed
        log.error = f"{type(exc).__name__}: {exc}"
        ready.set()


async def _slow_client(
    base: str, token: str, log: ClientLog, ready: asyncio.Event, stop: asyncio.Event
) -> None:
    """Reads at most ``SLOW_READ_BYTES`` per second until the producer is done, then catches up.

    Built on the sans-I/O protocol over a raw socket with a tiny receive buffer: a high-level
    client library keeps reading into user space, so the backlog would never reach the server.
    """
    host, port = base.split(":")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    sock.setblocking(False)
    loop = asyncio.get_running_loop()
    try:
        await loop.sock_connect(sock, (host, int(port)))
        reader, writer = await asyncio.open_connection(sock=sock, limit=SLOW_READ_BYTES)
        proto = ClientProtocol(
            parse_uri(f"ws://{base}/ws/live"),
            subprotocols=[Subprotocol(SUBPROTOCOL), Subprotocol(f"bearer.{token}")],
            max_size=None,
        )
        proto.send_request(proto.connect())
        while not stop.is_set():
            for data in proto.data_to_send():
                writer.write(data)
            await writer.drain()
            try:
                chunk = await asyncio.wait_for(reader.read(SLOW_READ_BYTES), timeout=0.5)
            except TimeoutError:
                continue
            if not chunk:
                raise ConnectionError("server closed the connection")
            proto.receive_data(chunk)
            for event in proto.events_received():
                if isinstance(event, Frame) and event.opcode is Opcode.TEXT:
                    _record(log, event.data.decode(), loop.time())
                    ready.set()
            if not log.draining:
                await asyncio.sleep(1.0)
        writer.close()
    except Exception as exc:  # recorded and asserted on, never swallowed
        log.error = f"{type(exc).__name__}: {exc}"
        ready.set()


async def _produce(redis: Any, published: list[str], alerts: dict[str, float]) -> None:
    """Publish RATE msg/s in 100 ms chunks on a fixed schedule, plus one alert per second."""
    pool = [streams.encode_entry(m) for _, m in fixture_messages(2000)]
    per_chunk = max(1, round(RATE * CHUNK_S))
    chunks = round(DURATION_S / CHUNK_S)
    loop = asyncio.get_running_loop()
    next_at = loop.time()
    i = 0
    for c in range(chunks):
        pipe = redis.pipeline(transaction=False)
        for _ in range(per_chunk):
            pipe.xadd(streams.MESSAGES, pool[i % len(pool)])
            i += 1
        if c % round(1 / CHUNK_S) == 0:
            alert = make_alert(["0-1"], ts=time.time())
            alerts[str(alert.alert_id)] = alert.ts
            pipe.xadd(streams.ALERTS, streams.encode_entry(alert))
        ids = await pipe.execute()
        published += [x.decode() if isinstance(x, bytes) else str(x) for x in ids[:per_chunk]]
        next_at += CHUNK_S
        await asyncio.sleep(max(0.0, next_at - loop.time()))


async def test_ws_live_under_1000_msgs_per_second(  # type: ignore[no-untyped-def]
    cfg: BackendConfig, redis, redis_url: str, users: Users
) -> None:
    from app.main import create_app

    app = create_app(with_cfg(cfg, ws_enabled=True, consumers_enabled=False, redis_url=redis_url))
    async with running_server(app) as base:
        token = await _token(base, users.analyst_email)
        logs = [ClientLog(f"c{i}", slow=(i == N_CLIENTS - 1)) for i in range(N_CLIENTS)]
        stop = asyncio.Event()
        readies = [asyncio.Event() for _ in logs]
        tasks = [
            asyncio.create_task(
                (_slow_client if log.slow else _fast_client)(base, token, log, ev, stop)
            )
            for log, ev in zip(logs, readies, strict=True)
        ]
        async with asyncio.timeout(10):
            for ev in readies:
                await ev.wait()
        assert all(log.error is None for log in logs), [log.error for log in logs]

        published: list[str] = []
        published_alerts: dict[str, float] = {}
        t0 = time.time()
        await _produce(redis, published, published_alerts)
        produce_s = time.time() - t0

        # Let the last batches go out, then let the slow client catch up on its backlog.
        slow = logs[-1]
        slow.draining = True
        async with asyncio.timeout(30):
            while not all(
                len(log.alerts) == len(published_alerts)
                and (log.slow or len(log.message_ids) >= len(published))
                for log in logs
            ):
                await asyncio.sleep(0.1)
        await asyncio.sleep(0.3)
        stop.set()
        await asyncio.gather(*tasks)

    # ── results ────────────────────────────────────────────────────────────────
    fast = [log for log in logs if not log.slow]
    intervals_ms: list[float] = []
    for log in fast:
        arr = log.arrivals[WARMUP_FRAMES:]
        intervals_ms += [(b - a) * 1000 for a, b in itertools.pairwise(arr)]
    alert_latency_ms = [
        (got - published_alerts[aid]) * 1000 for log in fast for aid, got in log.alerts.items()
    ]
    result = {
        "test": "ws_live_load",
        "when": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": {"python": platform.python_version(), "machine": platform.machine()},
        "config": {
            "rate_msgs_per_s": RATE,
            "duration_s": DURATION_S,
            "clients": N_CLIENTS,
            "slow_clients": 1,
            "batch_ms": cfg.ws_batch_ms,
            "max_messages_per_batch": cfg.ws_max_messages_per_batch,
        },
        "published": {
            "messages": len(published),
            "alerts": len(published_alerts),
            "achieved_rate_msgs_per_s": round(len(published) / produce_s, 1),
        },
        "fast_clients": {
            "frames": sum(len(log.arrivals) for log in fast),
            "interval_ms": {
                "mean": round(statistics.fmean(intervals_ms), 2),
                "p5": round(percentile(intervals_ms, 5), 2),
                "p50": round(percentile(intervals_ms, 50), 2),
                "p95": round(percentile(intervals_ms, 95), 2),
                "p99": round(percentile(intervals_ms, 99), 2),
                "max": round(max(intervals_ms), 2),
            },
            "dropped": sum(log.dropped for log in fast),
            "messages_delivered_min": min(len(log.message_ids) for log in fast),
            "alert_latency_ms": {
                "p50": round(percentile(alert_latency_ms, 50), 2),
                "p95": round(percentile(alert_latency_ms, 95), 2),
                "max": round(max(alert_latency_ms), 2),
            },
            "max_frame_bytes": max(log.max_frame_bytes for log in fast),
        },
        "slow_client": {
            "frames": len(slow.arrivals),
            "messages_delivered": len(slow.message_ids),
            "dropped_reported": slow.dropped,
            "alerts_delivered": len(slow.alerts),
        },
        "errors": [log.error for log in logs if log.error],
    }
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))  # shown with -s / in CI logs

    # ── assertions ─────────────────────────────────────────────────────────────
    assert not result["errors"]
    iv = result["fast_clients"]["interval_ms"]
    assert 90 <= iv["p50"] <= 110, iv
    assert iv["p95"] <= 120, iv
    assert iv["p5"] >= 80, iv
    for log in fast:
        assert log.dropped == 0, log.name
        assert log.message_ids == published, f"{log.name}: missing, duplicated or reordered"
        assert log.seqs == list(range(log.seqs[0], log.seqs[0] + len(log.seqs))), log.name
        assert set(log.alerts) == set(published_alerts), log.name
    assert slow.dropped > 0, "the slow client never fell behind: the test did not exercise drops"
    assert set(slow.alerts) == set(published_alerts), "alerts must never be dropped"
    # Delivered + reported-dropped accounts for every published message: nothing vanishes silently.
    assert len(slow.message_ids) + slow.dropped == len(published)
