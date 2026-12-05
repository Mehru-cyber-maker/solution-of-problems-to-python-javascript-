"""FR-29: drones, messages (filters, keyset pagination) and per-minute traffic statistics."""

from __future__ import annotations

import pytest

from dronenet_common import WsMessage
from tests.conftest import Api
from tests.factories import fixture_messages, make_message, persist

MSGS = fixture_messages(300)


@pytest.fixture
async def seeded(api: Api) -> Api:
    await persist(api.state, messages=MSGS)
    return api


def _newest_first(pairs: list[tuple[str, object]]) -> list[str]:
    return [sid for sid, m in sorted(pairs, key=lambda p: (p[1].ts, p[0]), reverse=True)]  # type: ignore[attr-defined]


async def test_cursor_pagination_walks_every_message_once_newest_first(
    seeded: Api, analyst_h: dict[str, str]
) -> None:
    seen: list[str] = []
    cursor = None
    pages = 0
    while True:
        params: dict[str, str | int] = {"limit": 70}
        if cursor:
            params["cursor"] = cursor
        r = await seeded.client.get("/api/messages", params=params, headers=analyst_h)
        assert r.status_code == 200, r.text
        body = r.json()
        for item in body["items"]:
            WsMessage.model_validate(item)  # contract-valid
        seen += [i["id"] for i in body["items"]]
        pages += 1
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert pages == 5  # 70 + 70 + 70 + 70 + 20
    assert seen == _newest_first(MSGS)


@pytest.mark.parametrize(
    ("params", "predicate"),
    [
        ({"drone_id": 2}, lambda m: m.drone_id == 2),
        ({"msg_type": "ATTITUDE"}, lambda m: m.msg_type == "ATTITUDE"),
        ({"direction": "gcs_to_drone"}, lambda m: m.direction.value == "gcs_to_drone"),
        ({"src_port": 14581}, lambda m: m.src_port == 14581),
        (
            {"sys_id": 3, "msg_type": "HEARTBEAT"},
            lambda m: m.sys_id == 3 and m.msg_type == "HEARTBEAT",
        ),
        ({"src_ip": "127.0.0.1", "drone_id": 1}, lambda m: m.drone_id == 1),
    ],
    ids=["drone", "type", "direction", "port", "sys_id+type", "ip+drone"],
)
async def test_filters(seeded: Api, analyst_h: dict[str, str], params, predicate) -> None:  # type: ignore[no-untyped-def]
    r = await seeded.client.get("/api/messages", params=params | {"limit": 500}, headers=analyst_h)
    assert r.status_code == 200, r.text
    expected = _newest_first([(sid, m) for sid, m in MSGS if predicate(m)])
    assert expected, "the filter must select something"
    assert [i["id"] for i in r.json()["items"]] == expected


async def test_time_range_is_inclusive(seeded: Api, analyst_h: dict[str, str]) -> None:
    since, until = MSGS[50][1].ts, MSGS[149][1].ts
    r = await seeded.client.get(
        "/api/messages",
        params={"since": since, "until": until, "limit": 500},
        headers=analyst_h,
    )
    expected = {sid for sid, m in MSGS if since <= m.ts <= until}
    assert {i["id"] for i in r.json()["items"]} == expected


async def test_one_message_by_stream_id_and_404(seeded: Api, analyst_h: dict[str, str]) -> None:
    sid, msg = MSGS[7]
    r = await seeded.client.get(f"/api/messages/{sid}", headers=analyst_h)
    assert r.status_code == 200
    got = WsMessage.model_validate(r.json())
    assert got.id == sid
    assert got.msg.payload == msg.payload
    assert got.msg.raw_hex == msg.raw_hex
    assert (await seeded.client.get("/api/messages/1-999", headers=analyst_h)).status_code == 404


@pytest.mark.parametrize(
    "query",
    [
        "cursor=%21%21not-base64",
        "src_ip=not-an-ip",
        "limit=0",
        "limit=501",
        "drone_id=0",
        "msg_type=drop%20table",
        "direction=sideways",
    ],
)
async def test_bad_parameters_are_rejected(seeded: Api, analyst_h: dict[str, str], query) -> None:  # type: ignore[no-untyped-def]
    r = await seeded.client.get(f"/api/messages?{query}", headers=analyst_h)
    assert r.status_code in (400, 422), (query, r.status_code)


async def test_bad_message_id_is_rejected(api: Api, analyst_h: dict[str, str]) -> None:
    assert (await api.client.get("/api/messages/abc", headers=analyst_h)).status_code == 422


async def test_drones_are_tracked_from_messages(seeded: Api, analyst_h: dict[str, str]) -> None:
    r = await seeded.client.get("/api/drones", headers=analyst_h)
    assert [d["drone_id"] for d in r.json()] == [1, 2, 3]
    one = (await seeded.client.get("/api/drones/2", headers=analyst_h)).json()
    times = [m.ts for _, m in MSGS if m.drone_id == 2]
    assert one["first_seen"] == pytest.approx(min(times))
    assert one["last_seen"] == pytest.approx(max(times))
    assert (await seeded.client.get("/api/drones/9", headers=analyst_h)).status_code == 404


async def test_traffic_stats_count_messages_per_minute(api: Api, analyst_h: dict[str, str]) -> None:
    t0 = 1_764_756_000.0  # a minute boundary
    msgs = [
        (f"{int(t0 * 1000) + i}-0", make_message("x", t0 + i * 0.5, seq=i % 256, length=33))
        for i in range(150)  # 75 s: 120 in minute 0, 30 in minute 1
    ]
    msgs += [
        (f"{int(t0 * 1000) + 500 + i}-0", MSGS[i][1].model_copy(update={"ts": t0 + 10 + i}))
        for i in range(5)
    ]
    await persist(api.state, messages=msgs)
    r = await api.client.get(
        "/api/stats/traffic", params={"since": t0, "until": t0 + 120}, headers=analyst_h
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total_messages"] == 155
    assert body["by_type"]["COMMAND_LONG"] == 150
    cmd = [b for b in body["buckets"] if b["msg_type"] == "COMMAND_LONG"]
    assert [(b["bucket"], b["n"], b["unsigned_n"]) for b in cmd] == [
        (t0, 120, 120),
        (t0 + 60, 30, 30),
    ]
    assert sum(b["bytes"] for b in cmd) == 150 * 33
    only3 = await api.client.get(
        "/api/stats/traffic",
        params={"since": t0, "until": t0 + 120, "drone_id": 3},
        headers=analyst_h,
    )
    assert only3.json()["total_messages"] == sum(1 for _, m in msgs if m.drone_id == 3)


@pytest.mark.parametrize(
    "params", [{"since": 200, "until": 100}, {"since": 0, "until": 8 * 24 * 3600}]
)
async def test_traffic_stats_refuse_bad_ranges(api: Api, analyst_h: dict[str, str], params) -> None:  # type: ignore[no-untyped-def]
    r = await api.client.get("/api/stats/traffic", params=params, headers=analyst_h)
    assert r.status_code == 400


async def test_traffic_stats_default_to_the_last_15_minutes(
    api: Api, analyst_h: dict[str, str]
) -> None:
    now = api.clock()
    await persist(
        api.state,
        messages=[("1-0", make_message("1-0", now - 60)), ("2-0", make_message("2-0", now - 3600))],
    )
    body = (await api.client.get("/api/stats/traffic", headers=analyst_h)).json()
    assert body["until"] == pytest.approx(now)
    assert body["since"] == pytest.approx(now - 900)
    assert body["total_messages"] == 1
