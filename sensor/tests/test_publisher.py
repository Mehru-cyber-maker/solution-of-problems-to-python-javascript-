"""Publisher: bounded queue, contract-valid XADD, fail open when Redis is down (FR-3, FR-5)."""

from __future__ import annotations

import asyncio
import json

import fakeredis

from dronenet_common import Direction, MavMessage, streams
from dronenet_common.schemas import validate
from sensor.decode import Decoder, RawPacket
from sensor.metrics import Metrics
from sensor.publisher import Publisher
from tests.conftest import heartbeat


def pkt(seq: int = 0) -> RawPacket:
    return RawPacket(
        heartbeat(seq=seq),
        1000.0 + seq,
        0.0,
        1,
        ("127.0.0.1", 14580),
        ("127.0.0.1", 14550),
        Direction.DRONE_TO_GCS,
    )


class BrokenRedis:
    """A Redis client whose every command fails (server down)."""

    def pipeline(self, transaction: bool = False) -> BrokenRedis:
        return self

    def xadd(self, *args: object, **kwargs: object) -> None:
        return None

    async def execute(self) -> None:
        raise ConnectionError("Connection refused")


async def test_publishes_contract_valid_entries_with_maxlen() -> None:
    redis = fakeredis.FakeAsyncRedis()
    metrics = Metrics()
    pub = Publisher(redis, Decoder(), metrics, maxlen=1000)
    assert await pub.publish_batch([pkt(i) for i in range(3)]) == 3
    entries = await redis.xrange(streams.MESSAGES)
    assert len(entries) == 3
    for _id, fields in entries:
        data = json.loads(fields[b"data"])
        validate("mav_message", data)
    assert [MavMessage.model_validate_json(f[b"data"]).seq for _, f in entries] == [0, 1, 2]
    assert metrics.counters["published_total"] == 3
    assert metrics.redis_up


async def test_full_queue_drops_publish_not_forwarding() -> None:
    metrics = Metrics()
    pub = Publisher(fakeredis.FakeAsyncRedis(), Decoder(), metrics, queue_max=2)
    for i in range(5):
        pub.offer(pkt(i))  # never blocks, never raises
    assert pub.queue.qsize() == 2
    assert metrics.counters["publish_dropped_total"] == 3


async def test_redis_down_counts_drops_and_recovers() -> None:
    metrics = Metrics()
    metrics.redis_up = True
    pub = Publisher(BrokenRedis(), Decoder(), metrics)
    assert await pub.publish_batch([pkt(0), pkt(1)]) == 0
    assert metrics.counters["publish_dropped_total"] == 2
    assert metrics.counters["redis_errors_total"] == 1
    assert not metrics.redis_up
    pub.redis = fakeredis.FakeAsyncRedis()  # Redis is back
    assert await pub.publish_batch([pkt(2)]) == 1
    assert metrics.redis_up


async def test_run_loop_drains_the_queue_in_batches() -> None:
    redis = fakeredis.FakeAsyncRedis()
    pub = Publisher(redis, Decoder(), Metrics(), batch=4)
    for i in range(10):
        pub.offer(pkt(i))
    stop = asyncio.Event()
    task = asyncio.create_task(pub.run(stop))
    for _ in range(50):
        if await redis.xlen(streams.MESSAGES) == 10:
            break
        await asyncio.sleep(0.02)
    stop.set()
    await task
    assert await redis.xlen(streams.MESSAGES) == 10


async def test_bad_frames_are_counted() -> None:
    metrics = Metrics()
    pub = Publisher(fakeredis.FakeAsyncRedis(), Decoder(), metrics)
    junk = RawPacket(
        b"junk", 1.0, 0.0, 1, ("127.0.0.1", 1), ("127.0.0.1", 2), Direction.DRONE_TO_GCS
    )
    await pub.publish_batch([junk])
    assert metrics.counters["decode_bad_total"] == 1
