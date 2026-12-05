"""Bounded queue -> decode -> XADD mav:messages. Never on the forwarding path (fail open).

- ``offer`` never blocks: if the queue is full the packet is not published (counted), but it was
  already forwarded.
- If Redis fails, the batch is counted as dropped, the worker backs off, and the queue (bounded)
  holds what arrives meanwhile; publishing resumes automatically when Redis is back.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from typing import Any

from dronenet_common import streams
from sensor.decode import Decoder, RawPacket
from sensor.metrics import Metrics

log = logging.getLogger("sensor.publisher")

YIELD_EVERY = 50  # decode this many datagrams, then let the forwarding callbacks run


class Publisher:
    def __init__(
        self,
        redis: Any,
        decoder: Decoder,
        metrics: Metrics,
        *,
        maxlen: int = streams.MAXLEN[streams.MESSAGES],
        queue_max: int = 20_000,
        batch: int = 500,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.redis = redis
        self.decoder = decoder
        self.metrics = metrics
        self.maxlen = maxlen
        self.batch = batch
        self.monotonic = monotonic
        self.queue: asyncio.Queue[RawPacket] = asyncio.Queue(maxsize=queue_max)
        self._backoff = 0.5

    def offer(self, pkt: RawPacket) -> None:
        try:
            self.queue.put_nowait(pkt)
        except asyncio.QueueFull:
            self.metrics.inc("publish_dropped_total")

    async def _next_batch(self, stop: asyncio.Event) -> list[RawPacket]:
        while not stop.is_set():
            try:
                first = await asyncio.wait_for(self.queue.get(), timeout=0.5)
            except TimeoutError:
                continue
            batch = [first]
            while len(batch) < self.batch:
                try:
                    batch.append(self.queue.get_nowait())
                except asyncio.QueueEmpty:
                    break
            return batch
        return []

    async def publish_batch(self, batch: list[RawPacket]) -> int:
        """Decode and publish one batch. Returns the number of messages published (0 on failure)."""
        decoded: list[tuple[RawPacket, Any]] = []
        for i, pkt in enumerate(batch):
            for msg in self.decoder.decode(pkt):
                if msg.msg_type == "BAD_DATA":
                    self.metrics.inc("decode_bad_total")
                decoded.append((pkt, msg))
            if i % YIELD_EVERY == YIELD_EVERY - 1:
                await asyncio.sleep(0)
        if not decoded:
            return 0
        try:
            pipe = self.redis.pipeline(transaction=False)
            for i, (_pkt, msg) in enumerate(decoded):
                pipe.xadd(
                    streams.MESSAGES,
                    streams.encode_entry(msg),
                    maxlen=self.maxlen,
                    approximate=True,
                )
                if i % YIELD_EVERY == YIELD_EVERY - 1:
                    await asyncio.sleep(
                        0
                    )  # JSON encoding is CPU work: let the proxy forward in between
            await pipe.execute()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # any Redis failure: fail open
            self.metrics.inc("publish_dropped_total", len(decoded))
            self.metrics.inc("redis_errors_total")
            if self.metrics.redis_up:
                log.error(
                    "Redis unavailable: forwarding continues, publishing paused",
                    extra={"error": str(exc)[:200]},
                )
            self.metrics.redis_up = False
            return 0
        if not self.metrics.redis_up:
            log.info("Redis available: publishing to mav:messages")
        self.metrics.redis_up = True
        self.metrics.inc("published_total", len(decoded))
        now = self.monotonic()
        for pkt, _msg in decoded[:: max(1, len(decoded) // 20)]:  # sample ~20 per batch
            self.metrics.publish_latency.add((now - pkt.recv_mono) * 1000)
        return len(decoded)

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            batch = await self._next_batch(stop)
            if not batch:
                continue
            if await self.publish_batch(batch):
                self._backoff = 0.5
            else:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=self._backoff)
                self._backoff = min(self._backoff * 2, 2.0)  # NFR-9: resume <= 5 s after recovery
