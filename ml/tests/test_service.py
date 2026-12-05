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


class _FailingXadd:
    """Wraps a fake Redis; ``xadd`` to mav:alerts fails while ``down`` is set."""

    def __init__(self, r: fakeredis.FakeRedis) -> None:
        self._r = r
        self.down = False

    def __getattr__(self, name: str):  # type: ignore[no-untyped-def]
        return getattr(self._r, name)

    def xadd(self, stream: str, *a, **kw):  # type: ignore[no-untyped-def]
        if self.down and stream == streams.ALERTS:
            raise ConnectionError("redis went away")
        return self._r.xadd(stream, *a, **kw)


def test_alerts_survive_a_redis_failure_and_messages_are_not_counted_twice(
    mini_bundle: ModelBundle, mini_messages: list[Msg]
) -> None:
    """Same messages, same alerts, whether or not publishing failed half-way through."""
    cfg = dataclasses.replace(MINI_CFG, read_count=500, block_ms=1, metrics_port=0)
    msgs = mini_messages[:9000]

    def run(fail_at: int | None) -> tuple[list[str], int]:
        raw = fakeredis.FakeRedis()
        r = _FailingXadd(raw)
        s = Service(cfg, r, mini_bundle)
        raw.xgroup_create(streams.MESSAGES, cfg.consumer_group, id="0", mkstream=True)
        s.metrics.redis_up = True
        for m in msgs:
            raw.xadd(streams.MESSAGES, _entry(m))
        batches, pending = 0, False
        while True:  # the shape of Service.run: after a failure, re-read our pending entries first
            r.down = batches == fail_at
            batches += 1
            try:
                n = s.run_once("0" if pending else ">")
            except ConnectionError:
                assert s.unsent  # kept, not lost
                assert raw.xpending(streams.MESSAGES, "ml")["pending"] > 0  # nothing acked
                pending = True
                continue
            if pending:
                pending = n > 0
            elif n == 0 and not s.unsent:
                break
        types = [
            streams.decode_entry(Alert, f).attack_type.value for _, f in raw.xrange(streams.ALERTS)
        ]
        return types, s.engine.stats["messages"]

    clean_types, clean_count = run(None)
    assert clean_types
    for fail_at in (1, 5):
        types, count = run(fail_at)
        assert count == clean_count == len(msgs)
        assert sorted(types) == sorted(clean_types)
