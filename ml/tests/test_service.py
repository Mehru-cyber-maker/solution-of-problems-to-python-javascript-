"""The Redis loop: consumer group, ack after publish, invalid entries, health endpoints."""

from __future__ import annotations

import dataclasses
import json
import urllib.request

import fakeredis
import pytest
from tests.conftest import MINI_CFG

from dronenet_common import Alert, MavMessage, streams
from dronenet_common.schemas import validate
from ml.bundle import ModelBundle
from ml.io import Msg
from ml.service import Service, serve_health


def _entry(m: Msg) -> dict[str, str]:
    data = {
        "schema_version": 1,
        "ts": m.ts,
        "drone_id": m.drone_id,
        "src_ip": m.src_ip,
        "src_port": m.src_port,
        "dst_port": m.dst_port,
        "sys_id": m.sys_id,
        "comp_id": m.comp_id,
        "seq": m.seq,
        "msg_id": m.msg_id,
        "msg_type": m.msg_type,
        "length": m.length,
        "signed": m.signed,
        "payload": m.payload,
        "direction": m.direction,
    }
    if m.raw_hex:
        data["raw_hex"] = m.raw_hex
    return streams.encode_entry(MavMessage.model_validate(data))


@pytest.fixture
def svc(mini_bundle: ModelBundle) -> Service:
    r = fakeredis.FakeRedis()
    cfg = dataclasses.replace(MINI_CFG, read_count=1000, block_ms=1, metrics_port=0)
    s = Service(cfg, r, mini_bundle)
    r.xgroup_create(streams.MESSAGES, cfg.consumer_group, id="0", mkstream=True)
    s.ensure_group()  # existing group: BUSYGROUP is tolerated
    s.metrics.redis_up = True
    return s


def test_messages_in_alerts_out_and_everything_acknowledged(
    svc: Service, mini_messages: list[Msg]
) -> None:
    msgs = mini_messages[:9000]  # the first attack runs of the fixture
    for m in msgs:
        svc.r.xadd(streams.MESSAGES, _entry(m))
    svc.r.xadd(streams.MESSAGES, {"data": "{not json"})
    while svc.run_once(">"):
        pass
    alerts = [streams.decode_entry(Alert, f) for _, f in svc.r.xrange(streams.ALERTS)]
    assert alerts
    for a in alerts:
        validate("alert", a.to_json_dict())
        for ev in a.evidence_msg_ids:  # evidence IDs are real mav:messages entry IDs
            assert svc.r.xrange(streams.MESSAGES, ev, ev)
    assert svc.r.xpending(streams.MESSAGES, "ml")["pending"] == 0
    assert svc.metrics.counters["messages_invalid"] == 1
    assert svc.engine.stats["messages"] == len(msgs)
    assert svc.metrics.quantile(0.95) > 0


def test_unacknowledged_entries_are_reprocessed_after_a_restart(
    svc: Service, mini_messages: list[Msg], mini_bundle: ModelBundle
) -> None:
    for m in mini_messages[:500]:
        svc.r.xadd(streams.MESSAGES, _entry(m))
    svc.read(">")  # delivered, then the process "crashes" before acknowledging
    assert svc.r.xpending(streams.MESSAGES, "ml")["pending"] == 500
    restarted = Service(svc.cfg, svc.r, mini_bundle)
    restarted.metrics.redis_up = True
    assert restarted.run_once("0") == 500
    assert svc.r.xpending(streams.MESSAGES, "ml")["pending"] == 0


def test_health_endpoints(svc: Service) -> None:
    server = serve_health(svc.cfg, svc.metrics, svc.engine)
    port = server.server_address[1]
    try:

        def get(path: str) -> tuple[int, str]:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as resp:
                    return resp.status, resp.read().decode()
            except urllib.error.HTTPError as e:
                return e.code, e.read().decode()

        assert get("/healthz")[0] == 200
        assert json.loads(get("/readyz")[1])["ready"] is True
        svc.metrics.redis_up = False
        assert get("/readyz")[0] == 503
        code, text = get("/metrics")
        assert code == 200
        assert 'ml_window_inference_ms{quantile="0.95"}' in text
        assert "ml_model_info" in text
    finally:
        server.shutdown()
