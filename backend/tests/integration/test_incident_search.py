"""FR-37: incidents CRUD (audited) and similarity search with deterministic embeddings."""

from __future__ import annotations

import math

import asyncpg
import pytest

from app.db.models import EMBEDDING_DIM
from app.embeddings import HashingEmbedder, incident_text
from tests.conftest import Api

pytestmark = pytest.mark.integration

INCIDENTS = [
    {
        "title": "GPS jump over the north field",
        "summary": "GLOBAL_POSITION_INT showed an impossible 400 m jump; implied speed 4000 m/s.",
        "attack_type": "gps_tampering",
        "drone_id": 1,
    },
    {
        "title": "Heartbeat flood from port 14999",
        "summary": "Message rate rose to 2000/s of HEARTBEAT and PARAM_REQUEST_LIST spam.",
        "attack_type": "flooding",
        "drone_id": 2,
    },
    {
        "title": "Unsigned arm command from unknown sys_id 42",
        "summary": "COMMAND_LONG 400 (arm) from sys_id 42 on a new source port; not the GCS.",
        "attack_type": "command_injection",
        "drone_id": 1,
    },
]


def test_embeddings_are_deterministic_normalised_and_meaningful() -> None:
    e = HashingEmbedder()
    a = e.embed("unsigned COMMAND_LONG from unknown sys_id")
    assert a == HashingEmbedder().embed("unsigned COMMAND_LONG from unknown sys_id")
    assert len(a) == EMBEDDING_DIM
    assert math.isclose(math.fsum(x * x for x in a), 1.0, rel_tol=1e-9)
    assert e.embed("") == e.embed("   ")  # empty text still gets a unit vector
    assert math.isclose(math.fsum(x * x for x in e.embed("")), 1.0)

    def cos(x: list[float], y: list[float]) -> float:
        return math.fsum(p * q for p, q in zip(x, y, strict=True))

    near = e.embed("COMMAND_LONG unsigned from an unknown sys_id")
    far = e.embed("battery discharge residual during hover")
    assert cos(a, near) > cos(a, far)
    assert "drone 3" in incident_text("t", "s", "replay", "", 3)


@pytest.fixture
async def created(api: Api, analyst_h: dict[str, str]) -> list[dict]:  # type: ignore[type-arg]
    out = []
    for body in INCIDENTS:
        r = await api.client.post("/api/incidents", json=body, headers=analyst_h)
        assert r.status_code == 201, r.text
        out.append(r.json())
        api.clock.advance(1)
    return out


async def test_search_ranks_the_most_similar_incident_first(
    api: Api, created: list, analyst_h: dict[str, str]  # type: ignore[type-arg]
) -> None:
    r = await api.client.get(
        "/api/incidents/search",
        params={"q": "flood of HEARTBEAT messages at a high rate", "k": 2},
        headers=analyst_h,
    )
    assert r.status_code == 200, r.text
    matches = r.json()
    assert len(matches) == 2
    assert matches[0]["incident"]["id"] == created[1]["id"]
    assert 0 < matches[1]["similarity"] < matches[0]["similarity"] <= 1
    q = await api.client.get(
        "/api/incidents/search",
        params={"q": "unknown sys_id sent an arm COMMAND_LONG"},
        headers=analyst_h,
    )
    assert q.json()[0]["incident"]["id"] == created[2]["id"]


async def test_list_get_filter_and_404(
    api: Api, created: list, analyst_h: dict[str, str]  # type: ignore[type-arg]
) -> None:
    listed = (await api.client.get("/api/incidents", headers=analyst_h)).json()
    assert [i["id"] for i in listed["items"]] == [c["id"] for c in reversed(created)]
    d1 = (await api.client.get("/api/incidents?drone_id=1", headers=analyst_h)).json()
    assert {i["id"] for i in d1["items"]} == {created[0]["id"], created[2]["id"]}
    one = (await api.client.get(f"/api/incidents/{created[0]['id']}", headers=analyst_h)).json()
    assert one["title"] == INCIDENTS[0]["title"]
    missing = "00000000-0000-0000-0000-000000000000"
    assert (await api.client.get(f"/api/incidents/{missing}", headers=analyst_h)).status_code == 404


async def test_edit_re_embeds_and_both_writes_are_audited(
    api: Api, created: list, analyst_h: dict[str, str], pg: asyncpg.Connection  # type: ignore[type-arg]
) -> None:
    target = created[0]["id"]
    r = await api.client.patch(
        f"/api/incidents/{target}",
        json={"notes": "root cause: replayed MAVLink frames from a captured session"},
        headers=analyst_h,
    )
    assert r.status_code == 200, r.text
    top = (
        await api.client.get(
            "/api/incidents/search",
            params={"q": "replayed MAVLink frames captured session", "k": 1},
            headers=analyst_h,
        )
    ).json()
    assert top[0]["incident"]["id"] == target
    actions = [r["action"] for r in await pg.fetch("SELECT action FROM audit_log ORDER BY id")]
    assert actions.count("incident.create") == 3
    assert actions.count("incident.update") == 1
    model = await pg.fetchval("SELECT DISTINCT embedding_model FROM incidents")
    assert model == HashingEmbedder.name


@pytest.mark.parametrize(
    "body",
    [
        {"title": "x", "summary": "s"},
        {"title": "fine", "summary": ""},
        {"title": "ok!", "summary": "s", "drone_id": 0},
    ],
)
async def test_invalid_incidents_are_rejected(api: Api, analyst_h: dict[str, str], body) -> None:  # type: ignore[no-untyped-def]
    assert (
        await api.client.post("/api/incidents", json=body, headers=analyst_h)
    ).status_code == 422
