"""FR-30: /ws/live batch frames, backpressure (drop messages, never alerts or agent steps), auth.

Hub unit tests drive ``LiveHub.tick`` with fake sockets (deterministic). Integration tests run the
real app under uvicorn with a real Redis and connect with a WebSocket client.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import httpx
import pytest
import websockets
from websockets.exceptions import ConnectionClosed, InvalidStatus

from app.config import BackendConfig
from app.live import CLOSE_TRY_AGAIN, CLOSE_UNAUTHORIZED, LiveHub
from app.metrics import Metrics
from dronenet_common import WsFrame, streams
from tests.conftest import PASSWORD, FakeClock, Users, running_server, with_cfg
from tests.factories import fixture_messages, make_alert, make_step, xadd


# ── hub unit tests ──────────────────────────────────────────────────────────────
class FakeWs:
    """A socket whose send can be held (a slow client)."""

    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []
        self.gate = asyncio.Event()
        self.gate.set()
        self.closed: tuple[int, str] | None = None

    async def send_text(self, text: str) -> None:
        await self.gate.wait()
        frame = json.loads(text)
        WsFrame.model_validate(frame)  # every frame matches the contract
        self.frames.append(frame)

    async def close(self, code: int, reason: str) -> None:
        self.closed = (code, reason)


class HubState:
    def __init__(self, **cfg: Any) -> None:
        base = BackendConfig(database_url="postgresql+asyncpg://x/y", jwt_secret="s" * 40)
        self.cfg = with_cfg(base, **cfg)
        self.metrics = Metrics()
        self.clock = FakeClock()


def _fields(model: Any) -> dict[str, str]:
    return streams.encode_entry(model)


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


def _feed(hub: LiveHub, n_messages: int, *, start: int = 0) -> None:
    for sid, m in fixture_messages(start + n_messages)[start:]:
        hub.ingest(streams.MESSAGES, sid, _fields(m))


async def test_one_frame_per_tick_with_everything_queued_since_the_last() -> None:
    hub = LiveHub(HubState())  # type: ignore[arg-type]
    ws = FakeWs()
    hub.join(ws, "u", expires_at=hub.state.clock() + 900)
    _feed(hub, 5)
    alert = make_alert(["1764756000001-0"])
    hub.ingest(streams.ALERTS, "9-0", _fields(alert))
    hub.ingest(streams.AGENT_STEPS, "9-1", _fields(make_step(uuid.uuid4(), 0)))
    hub.tick()
    await _settle()
    hub.tick()  # nothing new: an empty frame still goes out (keep-alive, fixed cadence)
    await _settle()
    assert [f["seq"] for f in ws.frames] == [1, 2]
    first = ws.frames[0]
    assert [m["id"] for m in first["messages"]] == [sid for sid, _ in fixture_messages(5)]
    assert first["alerts"][0]["alert_id"] == str(alert.alert_id)
    assert len(first["agent_steps"]) == 1
    assert first["dropped"] == 0
    assert ws.frames[1]["messages"] == []


async def test_a_slow_client_loses_messages_never_alerts_and_others_are_unaffected() -> None:
    hub = LiveHub(HubState())  # type: ignore[arg-type]
    fast, slow = FakeWs(), FakeWs()
    hub.join(fast, "fast", expires_at=1e12)
    hub.join(slow, "slow", expires_at=1e12)
    slow.gate.clear()  # slow client's socket is full: its first frame never finishes sending

    _feed(hub, 10)
    hub.tick()  # tick 1: both get a frame (slow one stays "in flight")
    await _settle()
    _feed(hub, 20, start=10)
    hub.ingest(streams.ALERTS, "a-1", _fields(make_alert(["1-0"])))
    hub.tick()  # tick 2: slow is busy -> its 20 messages are dropped, the alert is kept
    await _settle()
    _feed(hub, 5, start=30)
    hub.ingest(streams.AGENT_STEPS, "s-1", _fields(make_step(uuid.uuid4(), 3)))
    hub.tick()  # tick 3: still busy -> 5 more dropped, the step is kept
    await _settle()

    assert [len(f["messages"]) for f in fast.frames] == [10, 20, 5]
    assert all(f["dropped"] == 0 for f in fast.frames)
    assert slow.frames == []  # nothing delivered yet

    slow.gate.set()  # the socket drains
    await _settle()
    hub.tick()
    await _settle()
    assert [f["seq"] for f in slow.frames] == [1, 2]
    caught_up = slow.frames[1]
    assert caught_up["dropped"] == 25  # reported, not silent
    assert len(caught_up["alerts"]) == 1  # alerts are never dropped
    assert len(caught_up["agent_steps"]) == 1  # agent steps are never dropped
    assert caught_up["messages"] == []
    metrics = hub.state.metrics.render().decode()
    assert "backend_ws_messages_dropped_total 25.0" in metrics


async def test_messages_beyond_the_per_batch_cap_are_reported_as_dropped() -> None:
    hub = LiveHub(HubState(ws_max_messages_per_batch=4))  # type: ignore[arg-type]
    ws = FakeWs()
    hub.join(ws, "u", expires_at=1e12)
    _feed(hub, 10)
    hub.tick()
    await _settle()
    frame = ws.frames[0]
    assert len(frame["messages"]) == 4
    assert frame["dropped"] == 6
    assert [m["id"] for m in frame["messages"]] == [sid for sid, _ in fixture_messages(10)[-4:]]


async def test_a_client_that_cannot_take_even_alerts_is_closed_not_silently_dropped() -> None:
    hub = LiveHub(HubState(ws_max_backlog=3))  # type: ignore[arg-type]
    ws = FakeWs()
    ws.gate.clear()
    hub.join(ws, "u", expires_at=1e12)
    hub.tick()
    await _settle()
    for i in range(4):
        hub.ingest(streams.ALERTS, f"a-{i}", _fields(make_alert(["1-0"])))
    hub.tick()
    await _settle()
    assert ws.closed == (CLOSE_TRY_AGAIN, "client too slow")


async def test_the_socket_is_closed_when_the_token_expires() -> None:
    hub = LiveHub(HubState())  # type: ignore[arg-type]
    ws = FakeWs()
    hub.join(ws, "u", expires_at=hub.state.clock() + 60)
    hub.tick()
    hub.state.clock.advance(60)
    hub.tick()
    await _settle()
    assert len(ws.frames) == 1
    assert ws.closed == (CLOSE_UNAUTHORIZED, "token expired")


async def test_entries_violating_the_contract_never_reach_clients() -> None:
    hub = LiveHub(HubState())  # type: ignore[arg-type]
    ws = FakeWs()
    hub.join(ws, "u", expires_at=1e12)
    hub.ingest(streams.MESSAGES, "1-0", {b"data": b'{"ts": "nope"}'})
    hub.ingest(streams.ALERTS, "1-1", {b"data": b'{"alert_id": 5}'})
    hub.tick()
    await _settle()
    assert ws.frames[0]["messages"] == []
    assert ws.frames[0]["alerts"] == []


# ── integration: real uvicorn + Redis ───────────────────────────────────────────
async def _token(base: str, email: str) -> str:
    async with httpx.AsyncClient(base_url=f"http://{base}") as c:
        r = await c.post("/api/auth/login", json={"email": email, "password": PASSWORD})
        assert r.status_code == 200, r.text
        return str(r.json()["access_token"])


def _app(cfg: BackendConfig, redis_url: str) -> Any:
    from app.main import create_app

    live = with_cfg(cfg, ws_enabled=True, consumers_enabled=False, redis_url=redis_url)
    return create_app(live)


async def test_live_feed_streams_published_entries(cfg, redis, redis_url, users: Users) -> None:  # type: ignore[no-untyped-def]
    async with running_server(_app(cfg, redis_url)) as base:
        token = await _token(base, users.analyst_email)
        async with websockets.connect(
            f"ws://{base}/ws/live", subprotocols=["dronenet.v1", f"bearer.{token}"]
        ) as ws:
            assert ws.subprotocol == "dronenet.v1"
            await asyncio.sleep(0.3)  # the hub's reader is following the streams now
            msgs = fixture_messages(30)
            for sid, m in msgs:
                await xadd(redis, streams.MESSAGES, m, sid)
            alert = make_alert([msgs[0][0]])
            await xadd(redis, streams.ALERTS, alert)
            got_ids: list[str] = []
            got_alerts: list[str] = []
            seqs: list[int] = []
            async with asyncio.timeout(5):
                while len(got_ids) < 30 or not got_alerts:
                    frame = WsFrame.model_validate_json(await ws.recv())
                    seqs.append(frame.seq)
                    got_ids += [m.id for m in frame.messages]
                    got_alerts += [str(a.alert_id) for a in frame.alerts]
            assert got_ids == [sid for sid, _ in msgs]
            assert got_alerts == [str(alert.alert_id)]
            assert seqs == sorted(seqs)


@pytest.mark.parametrize(
    "protocols",
    [None, ["dronenet.v1"], ["dronenet.v1", "bearer.not-a-token"], ["bearer.x"]],
    ids=["none", "no-token", "bad-token", "no-protocol"],
)
async def test_live_feed_refuses_missing_or_invalid_tokens(  # type: ignore[no-untyped-def]
    cfg, redis_url, users, protocols
) -> None:
    async with running_server(_app(cfg, redis_url)) as base:
        with pytest.raises((InvalidStatus, ConnectionClosed)):
            async with websockets.connect(f"ws://{base}/ws/live", subprotocols=protocols) as ws:
                await ws.recv()
