"""FR-29: alerts (filters, pagination, evidence, audited status changes)."""

from __future__ import annotations

import uuid

import asyncpg
import pytest

from app.api.schemas import AlertOut
from tests.conftest import Api, Users
from tests.factories import fixture_messages, make_alert, persist

MSGS = fixture_messages(20)


def _alerts() -> list:  # type: ignore[type-arg]
    return [
        make_alert([MSGS[0][0]], ts=1_000.0, attack_type="replay", score=0.6, drone_id=1),
        make_alert([MSGS[1][0]], ts=2_000.0, attack_type="flooding", score=0.8, drone_id=2),
        make_alert([MSGS[2][0]], ts=3_000.0, attack_type="replay", score=0.95, drone_id=2),
        make_alert([MSGS[3][0]], ts=4_000.0, attack_type="command_injection", score=0.99),
    ]


@pytest.fixture
async def alerts(api: Api) -> list:  # type: ignore[type-arg]
    rows = _alerts()
    await persist(api.state, messages=MSGS, alerts=rows)
    return rows


async def test_list_is_newest_first_and_contract_valid(
    api: Api, alerts: list, analyst_h: dict[str, str]  # type: ignore[type-arg]
) -> None:
    r = await api.client.get("/api/alerts", headers=analyst_h)
    assert r.status_code == 200
    items = [AlertOut.model_validate(i) for i in r.json()["items"]]
    assert [str(i.alert_id) for i in items] == [str(a.alert_id) for a in reversed(alerts)]
    assert all(i.updates == 1 for i in items)  # one version each (no re-delivered changes)


async def test_pagination(api: Api, alerts: list, analyst_h: dict[str, str]) -> None:  # type: ignore[type-arg]
    first = (await api.client.get("/api/alerts?limit=3", headers=analyst_h)).json()
    assert len(first["items"]) == 3
    second = (
        await api.client.get(
            "/api/alerts", params={"limit": 3, "cursor": first["next_cursor"]}, headers=analyst_h
        )
    ).json()
    assert [i["alert_id"] for i in second["items"]] == [str(alerts[0].alert_id)]
    assert second["next_cursor"] is None


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"attack_type": "replay"}, [2, 0]),
        ({"drone_id": 2}, [2, 1]),
        ({"min_score": 0.9}, [3, 2]),
        ({"since": 2_000, "until": 3_000}, [2, 1]),
        ({"status": "open", "attack_type": "flooding"}, [1]),
        ({"status": "resolved"}, []),
    ],
)
async def test_filters(api: Api, alerts, analyst_h, params, expected) -> None:  # type: ignore[no-untyped-def]
    r = await api.client.get("/api/alerts", params=params, headers=analyst_h)
    assert r.status_code == 200, r.text
    assert [i["alert_id"] for i in r.json()["items"]] == [str(alerts[i].alert_id) for i in expected]


async def test_one_alert_and_404(api: Api, alerts: list, analyst_h: dict[str, str]) -> None:  # type: ignore[type-arg]
    r = await api.client.get(f"/api/alerts/{alerts[1].alert_id}", headers=analyst_h)
    assert r.json()["attack_type"] == "flooding"
    assert (
        await api.client.get(f"/api/alerts/{uuid.uuid4()}", headers=analyst_h)
    ).status_code == 404
    assert (await api.client.get("/api/alerts/not-a-uuid", headers=analyst_h)).status_code == 422


async def test_evidence_is_returned_in_cited_order_and_missing_ids_are_skipped(
    api: Api, analyst_h: dict[str, str]
) -> None:
    cited = [MSGS[5][0], "1-1", MSGS[2][0], MSGS[9][0]]  # "1-1" was never persisted
    alert = make_alert(cited)
    await persist(api.state, messages=MSGS, alerts=[alert])
    r = await api.client.get(f"/api/alerts/{alert.alert_id}/evidence", headers=analyst_h)
    assert r.status_code == 200
    assert [m["id"] for m in r.json()] == [MSGS[5][0], MSGS[2][0], MSGS[9][0]]


async def test_status_change_is_audited_with_actor_and_reason(
    api: Api, alerts: list, analyst_h: dict[str, str], users: Users, pg: asyncpg.Connection  # type: ignore[type-arg]
) -> None:
    target = alerts[0].alert_id
    api.clock.advance(30)
    r = await api.client.patch(
        f"/api/alerts/{target}",
        json={"status": "dismissed", "reason": "benign maintenance replay"},
        headers=analyst_h,
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "dismissed"
    assert r.json()["updated_at"] == pytest.approx(api.clock())
    row = await pg.fetchrow("SELECT * FROM audit_log WHERE action = 'alert.status'")
    assert row["actor_id"] == users.analyst
    assert row["reason"] == "benign maintenance replay"
    assert row["target_id"] == str(target)


@pytest.mark.parametrize(
    "body",
    [
        {"status": "awaiting_approval", "reason": "only the agent may"},
        {"status": "resolved"},
        {"status": "resolved", "reason": "x"},
        {"status": "bogus", "reason": "nope nope"},
    ],
    ids=["awaiting_approval", "no-reason", "short-reason", "bad-status"],
)
async def test_invalid_status_changes_are_rejected(api, alerts, analyst_h, body) -> None:  # type: ignore[no-untyped-def]
    r = await api.client.patch(f"/api/alerts/{alerts[0].alert_id}", json=body, headers=analyst_h)
    assert r.status_code == 422


async def test_an_alert_awaiting_approval_cannot_be_changed_directly(
    api: Api, alerts: list, analyst_h: dict[str, str], pg: asyncpg.Connection  # type: ignore[type-arg]
) -> None:
    target = alerts[0].alert_id
    await pg.execute("UPDATE alerts SET status = 'awaiting_approval' WHERE alert_id = $1", target)
    r = await api.client.patch(
        f"/api/alerts/{target}",
        json={"status": "resolved", "reason": "skip the admin"},
        headers=analyst_h,
    )
    assert r.status_code == 409
    assert (
        await pg.fetchval("SELECT status FROM alerts WHERE alert_id = $1", target)
        == "awaiting_approval"
    )
    assert await pg.fetchval("SELECT count(*) FROM audit_log WHERE action = 'alert.status'") == 0
