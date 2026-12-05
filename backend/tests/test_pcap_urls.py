"""FR-36: PCAPs only through short-lived pre-signed URLs; every URL handed out is audited."""

from __future__ import annotations

from collections.abc import AsyncIterator
from urllib.parse import parse_qs, urlparse

import asyncpg
import pytest

from app.config import BackendConfig
from app.pcaps import MinioPcapStore, PcapObject, make_store
from tests.conftest import Api, FakeClock, Users, make_api, with_cfg

OBJECTS = [
    PcapObject("2026/12/04/sensor-0001.pcap", 1024, 1_796_400_000.0, {"drone_id": "1"}),
    PcapObject("2026/12/04/sensor-0002.pcap", 2048, 1_796_400_060.0, {}),
    PcapObject("2026/12/05/sensor-0003.pcapng", 4096, None, {}),
]


class FakeStore:
    def __init__(self) -> None:
        self.presigned: list[tuple[str, int]] = []

    def list(self, prefix: str, limit: int) -> list[PcapObject]:
        return [o for o in OBJECTS if o.object_name.startswith(prefix)][:limit]

    def presign(self, object_name: str, ttl_s: int) -> str:
        self.presigned.append((object_name, ttl_s))
        return f"https://minio.example/pcaps/{object_name}?X-Amz-Expires={ttl_s}"


@pytest.fixture
async def store_api(cfg: BackendConfig, clock: FakeClock) -> AsyncIterator[Api]:
    async for a in make_api(cfg, clock, pcap_store=FakeStore()):
        yield a


async def test_list_with_and_without_a_day_prefix(store_api: Api, users: Users) -> None:
    h = await store_api.headers(users.analyst_email)
    all_ = (await store_api.client.get("/api/pcaps", headers=h)).json()
    assert [o["object_name"] for o in all_] == [o.object_name for o in OBJECTS]
    day = (await store_api.client.get("/api/pcaps?prefix=2026/12/05", headers=h)).json()
    assert [o["object_name"] for o in day] == ["2026/12/05/sensor-0003.pcapng"]
    assert all_[0]["metadata"] == {"drone_id": "1"}


async def test_url_is_short_lived_and_audited(
    store_api: Api, users: Users, pg: asyncpg.Connection
) -> None:
    h = await store_api.headers(users.analyst_email)
    name = OBJECTS[0].object_name
    r = await store_api.client.get("/api/pcaps/url", params={"object_name": name}, headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["expires_in"] == 300
    assert "X-Amz-Expires=300" in body["url"]
    assert store_api.state.pcap_store.presigned == [(name, 300)]
    row = await pg.fetchrow("SELECT * FROM audit_log WHERE action = 'pcap.url'")
    assert row["actor_id"] == users.analyst
    assert '"ttl_s": 300' in row["data"]


@pytest.mark.parametrize(
    "object_name",
    [
        "../../etc/passwd",
        "2026/12/04/../../secret.pcap",
        "models/xgb.json",
        "2026/12/04/sensor.pcap?x=1",
        "/2026/12/04/a.pcap",
        "2026/12/04/a.txt",
    ],
)
async def test_only_capture_object_names_are_signed(
    store_api: Api, users: Users, object_name: str
) -> None:
    h = await store_api.headers(users.analyst_email)
    r = await store_api.client.get("/api/pcaps/url", params={"object_name": object_name}, headers=h)
    assert r.status_code == 422
    assert store_api.state.pcap_store.presigned == []


@pytest.mark.parametrize("prefix", ["..", "2026/12/04/x", "models", "2026-12"])
async def test_bad_prefixes_are_rejected(store_api: Api, users: Users, prefix: str) -> None:
    h = await store_api.headers(users.analyst_email)
    r = await store_api.client.get("/api/pcaps", params={"prefix": prefix}, headers=h)
    assert r.status_code == 422


async def test_without_storage_configured_the_endpoints_answer_503(
    api: Api, analyst_h: dict[str, str]
) -> None:
    assert api.state.pcap_store is None  # no MinIO credentials in the test config
    assert (await api.client.get("/api/pcaps", headers=analyst_h)).status_code == 503
    r = await api.client.get(
        "/api/pcaps/url", params={"object_name": OBJECTS[0].object_name}, headers=analyst_h
    )
    assert r.status_code == 503


class BrokenStore:
    def list(self, prefix: str, limit: int) -> list[PcapObject]:
        raise ConnectionRefusedError("minio down")

    def presign(self, object_name: str, ttl_s: int) -> str:
        raise ConnectionRefusedError("minio down")


async def test_storage_failure_answers_503_with_detail_and_cors(
    cfg: BackendConfig, clock: FakeClock, users: Users
) -> None:
    """A MinIO outage is the backend's own 503, not a bare 500.

    The browser can read it (CORS), and the web UI does not mistake it for the backend being
    down (offline banner).
    """
    async for a in make_api(cfg, clock, pcap_store=BrokenStore()):
        h = await a.headers(users.analyst_email) | {"Origin": cfg.cors_origin}
        r = await a.client.get("/api/pcaps", headers=h)
        assert r.status_code == 503
        assert r.json() == {"detail": "PCAP storage unavailable"}
        assert r.headers["access-control-allow-origin"] == cfg.cors_origin
        r = await a.client.get(
            "/api/pcaps/url", params={"object_name": OBJECTS[0].object_name}, headers=h
        )
        assert r.status_code == 503


def test_minio_store_signs_locally_for_the_public_endpoint() -> None:
    """Real MinIO client, no server: signing needs no network when the region is preset."""
    cfg = BackendConfig(
        database_url="postgresql+asyncpg://x/y",
        jwt_secret="s" * 40,
        minio_endpoint="http://minio:9000",
        minio_public_endpoint="http://127.0.0.1:9000",
        minio_access_key="minio-test-access",
        minio_secret_key="minio-test-secret-key",  # noqa: S106 - fake, offline signing
        minio_presign_ttl_s=120,
    )
    store = make_store(cfg)
    assert isinstance(store, MinioPcapStore)
    url = urlparse(store.presign("2026/12/04/sensor-0001.pcap", 120))
    q = parse_qs(url.query)
    assert url.netloc == "127.0.0.1:9000"  # the browser-reachable host, not the compose one
    assert url.path == "/pcaps/2026/12/04/sensor-0001.pcap"
    assert q["X-Amz-Expires"] == ["120"]
    assert q["X-Amz-Credential"][0].startswith("minio-test-access/")
    assert "minio-test-secret-key" not in url.geturl()


def test_no_credentials_means_no_store() -> None:
    cfg = BackendConfig(database_url="postgresql+asyncpg://x/y", jwt_secret="s" * 40)
    assert make_store(cfg) is None
    assert make_store(with_cfg(cfg, minio_access_key="a")) is None
