"""Block enforcement state (FR-4, FR-6) and the mav:control consumer."""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

import fakeredis
import pytest

from dronenet_common import Control, streams
from sensor.control import Blocklist, ControlConsumer
from sensor.metrics import Metrics

ATTACKER = ("127.0.0.1", 14999)
GCS = ("127.0.0.1", 14550)
NOW = 1000.0


def control(
    action: str = "block_sender",
    src: tuple[str, int] = ATTACKER,
    sys_id: int = 42,
    expires_at: float = NOW + 3600,
) -> Control:
    return Control.model_validate(
        {
            "schema_version": 1,
            "control_id": str(uuid.uuid4()),
            "action": action,
            "approval_id": str(uuid.uuid4()),
            "match": {"src_ip": src[0], "src_port": src[1], "sys_id": sys_id},
            "expires_at": expires_at,
            "ts": min(NOW - 1, expires_at - 1),
        }
    )


def blocklist() -> Blocklist:
    return Blocklist(protected=frozenset({GCS, ("127.0.0.1", 14580)}), metrics=Metrics())


def test_block_matches_endpoint_and_sys_id_only() -> None:
    bl = blocklist()
    assert bl.apply(control(), NOW) == "blocked"
    assert bl.match(ATTACKER, lambda: [42], NOW) is not None
    assert bl.match(ATTACKER, lambda: [43], NOW) is None  # other sys_id from the same endpoint
    assert bl.match(("127.0.0.1", 15000), lambda: [42], NOW) is None  # same sys_id, other endpoint
    assert bl.match(ATTACKER, lambda: [1, 42], NOW) is not None  # any frame in the datagram


def test_sys_ids_are_not_parsed_when_endpoint_is_not_blocked() -> None:
    bl = blocklist()
    bl.apply(control(), NOW)

    def boom() -> list[int]:
        raise AssertionError("header parsed although the endpoint has no block")

    assert bl.match(("127.0.0.1", 1), boom, NOW) is None


def test_unblock_removes_the_block() -> None:
    bl = blocklist()
    bl.apply(control(), NOW)
    assert bl.apply(control("unblock_sender"), NOW) == "unblocked"
    assert bl.match(ATTACKER, lambda: [42], NOW) is None
    assert not bl


def test_block_expires() -> None:
    bl = blocklist()
    bl.apply(control(expires_at=NOW + 10), NOW)
    assert bl.match(ATTACKER, lambda: [42], NOW + 9.9) is not None
    assert bl.match(ATTACKER, lambda: [42], NOW + 10) is None
    assert bl.active(NOW + 10) == []


def test_already_expired_control_is_ignored() -> None:
    bl = blocklist()
    assert bl.apply(control(expires_at=NOW - 1), NOW) == "expired"
    assert not bl


def test_protected_endpoints_are_never_blocked(caplog: pytest.LogCaptureFixture) -> None:
    bl = blocklist()
    with caplog.at_level(logging.WARNING):
        assert bl.apply(control(src=GCS, sys_id=255), NOW) == "refused_protected"
    assert bl.match(GCS, lambda: [255], NOW) is None
    assert bl.metrics.counters["control_rejected_total"] == 1
    assert "protected endpoint" in caplog.text


def test_drops_are_counted_and_logged_with_a_summary(caplog: pytest.LogCaptureFixture) -> None:
    bl = blocklist()
    bl.apply(control(), NOW)
    block = bl.match(ATTACKER, lambda: [42], NOW)
    assert block is not None
    with caplog.at_level(logging.INFO):
        for _ in range(5):
            bl.record_drop(block)
        bl.log_drop_summary()
    assert bl.metrics.counters["blocked_total"] == 5
    first = [r for r in caplog.records if r.getMessage() == "dropped packet from blocked sender"]
    summary = [r for r in caplog.records if r.getMessage() == "blocked sender drop summary"]
    assert len(first) == 1  # first drop logged at WARNING, the rest at DEBUG
    assert summary[0].__dict__["dropped_last_s"] == 5
    assert summary[0].__dict__["approval_id"] == block.approval_id


async def _consumer(entries: list[dict[str, Any]]) -> tuple[ControlConsumer, Blocklist]:
    redis = fakeredis.FakeAsyncRedis()
    for fields in entries:
        await redis.xadd(streams.CONTROL, fields)
    bl = blocklist()
    consumer = ControlConsumer(redis, bl, lambda: NOW, bl.metrics, block_ms=10)
    return consumer, bl


async def test_consumer_rebuilds_state_from_the_whole_stream_in_order() -> None:
    consumer, bl = await _consumer(
        [
            streams.encode_entry(control()),
            streams.encode_entry(control(sys_id=43)),
            streams.encode_entry(control("unblock_sender", sys_id=43)),
        ]
    )
    assert await consumer.poll_once() == 3
    assert [b.sys_id for b in bl.active(NOW)] == [42]


async def test_consumer_skips_invalid_entries_and_keeps_going() -> None:
    bad = {"data": '{"schema_version": 1, "action": "delete_drone"}'}
    consumer, bl = await _consumer([bad, {"other": "x"}, streams.encode_entry(control())])
    assert await consumer.poll_once() == 3
    assert bl.metrics.counters["control_rejected_total"] == 2
    assert len(bl.active(NOW)) == 1


async def test_consumer_follows_new_entries() -> None:
    consumer, bl = await _consumer([])
    assert await consumer.poll_once() == 0
    await consumer.redis.xadd(streams.CONTROL, streams.encode_entry(control()))
    assert await consumer.poll_once() == 1
    assert len(bl.active(NOW)) == 1


class _Down:
    """A Redis client whose server is unreachable."""

    async def xread(self, *args: Any, **kwargs: Any) -> Any:
        raise ConnectionError("Connection refused")


async def _run_briefly(consumer: ControlConsumer, seconds: float = 0.1) -> None:
    stop = asyncio.Event()
    task = asyncio.create_task(consumer.run(stop))
    await asyncio.sleep(seconds)
    stop.set()
    await asyncio.wait_for(task, 3)


async def test_a_successful_read_marks_redis_up_before_any_traffic() -> None:
    """/readyz no longer waits for the first publish (Phase 6 known issue)."""
    consumer, bl = await _consumer([])
    assert not bl.metrics.redis_up
    await _run_briefly(consumer)
    assert bl.metrics.redis_up


async def test_a_failed_read_marks_redis_down_and_keeps_enforcing() -> None:
    consumer, bl = await _consumer([streams.encode_entry(control())])
    await consumer.poll_once()
    bl.metrics.redis_up = True
    consumer.redis = _Down()
    await _run_briefly(consumer)
    assert not bl.metrics.redis_up
    assert bl.metrics.counters["redis_errors_total"] >= 1
    assert len(bl.active(NOW)) == 1  # the block stays enforced while Redis is down
