"""Configuration defaults (port map of ADR-0003), metrics rendering and the health endpoint."""

from __future__ import annotations

import asyncio
import json

import pytest

from sensor.config import SensorConfig
from sensor.health import serve_health
from sensor.metrics import LatencyReservoir, Metrics
from tests.conftest import free_udp_ports


def test_default_port_map_for_three_drones() -> None:
    cfg = SensorConfig.from_env({})
    assert [
        (link.drone_id, link.listen_port, link.drone_port, link.gcs_side_port) for link in cfg.links
    ] == [
        (1, 14540, 14580, 14560),
        (2, 14541, 14581, 14561),
        (3, 14542, 14582, 14562),
    ]
    assert cfg.gcs_endpoint == ("127.0.0.1", 14550)
    assert cfg.listen_host == "127.0.0.1"  # not exposed on the LAN by default (NFR-17)
    assert cfg.drone_sys_ids == {1, 2, 3}
    assert cfg.gcs_sys_ids == {255}
    assert cfg.protected_endpoints == {
        ("127.0.0.1", 14550),
        ("127.0.0.1", 14580),
        ("127.0.0.1", 14581),
        ("127.0.0.1", 14582),
    }


def test_env_overrides_and_secret_not_in_repr() -> None:
    cfg = SensorConfig.from_env(
        {
            "SENSOR_DRONES": "1",
            "SENSOR_GCS_SYS_IDS": "255, 254",
            "SENSOR_PCAP_ROTATE_MB": "5",
            "SENSOR_RAW_HEX": "false",
            "MINIO_ROOT_PASSWORD": "s3cret",
        }
    )
    assert len(cfg.links) == 1
    assert cfg.gcs_sys_ids == {254, 255}
    assert cfg.pcap_rotate_bytes == 5 * 1024 * 1024
    assert cfg.include_raw_hex is False
    assert "s3cret" not in repr(cfg)


@pytest.mark.parametrize("n", ["0", "33"])
def test_drone_count_is_bounded(n: str) -> None:
    with pytest.raises(ValueError, match="SENSOR_DRONES"):
        SensorConfig.from_env({"SENSOR_DRONES": n})


def test_latency_reservoir_quantiles() -> None:
    res = LatencyReservoir(size=1000)
    for v in range(1, 101):  # 1..100 ms
        res.add(float(v))
    assert res.quantile(0.5) == 51.0
    assert res.quantile(0.99) == 100.0
    assert LatencyReservoir().quantile(0.5) == 0.0


def test_reservoir_keeps_a_bounded_sample() -> None:
    res = LatencyReservoir(size=10)
    for v in range(1000):
        res.add(float(v))
    assert len(res.samples) == 10
    assert res.seen == 1000


def test_metrics_render_prometheus_text() -> None:
    m = Metrics()
    m.inc("forwarded_total", 3)
    text = m.render()
    assert "sensor_forwarded_total 3" in text
    assert "# TYPE sensor_forward_latency_ms summary" in text
    assert "sensor_redis_up 0" in text


async def _get(port: int, path: str) -> tuple[int, str]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(f"GET {path} HTTP/1.1\r\n\r\n".encode())
    await writer.drain()
    raw = (await reader.read()).decode()
    writer.close()
    head, _, body = raw.partition("\r\n\r\n")
    return int(head.split()[1]), body


async def test_health_endpoints() -> None:
    port = free_udp_ports(1)[0]
    checks = {"proxy": True, "redis": False}
    server = await serve_health("127.0.0.1", port, Metrics(), lambda: checks)
    try:
        assert await _get(port, "/healthz") == (200, json.dumps({"status": "ok"}))
        status, body = await _get(port, "/readyz")
        assert status == 503
        assert json.loads(body)["redis"] is False
        checks["redis"] = True
        assert (await _get(port, "/readyz"))[0] == 200
        status, body = await _get(port, "/metrics")
        assert status == 200
        assert "sensor_published_total 0" in body
        assert (await _get(port, "/nope"))[0] == 404
    finally:
        server.close()
