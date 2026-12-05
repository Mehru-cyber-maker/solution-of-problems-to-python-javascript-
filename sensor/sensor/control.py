"""Block enforcement: apply ``mav:control`` entries (written only after admin approval).

A block matches a datagram when its source (ip, port) equals the block's and any frame in it carries
the block's sys_id. Blocks lapse at ``expires_at``. Protected endpoints (GCS, drones) are never
blocked (FR-6).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from dronenet_common import Control, ControlAction, streams
from sensor.metrics import Metrics

log = logging.getLogger("sensor.control")

Endpoint = tuple[str, int]


@dataclass
class Block:
    control_id: str
    approval_id: str
    src: Endpoint
    sys_id: int
    expires_at: float
    dropped: int = 0
    dropped_since_log: int = 0


@dataclass
class Blocklist:
    protected: frozenset[Endpoint]
    metrics: Metrics = field(default_factory=Metrics)
    _blocks: dict[Endpoint, dict[int, Block]] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self._blocks)

    def active(self, now: float) -> list[Block]:
        self.purge(now)
        return [b for by_sys in self._blocks.values() for b in by_sys.values()]

    def apply(self, control: Control, now: float) -> str:
        src: Endpoint = (control.match.src_ip, control.match.src_port)
        sys_id = control.match.sys_id
        extra = {
            "control_id": str(control.control_id),
            "approval_id": str(control.approval_id),
            "src": f"{src[0]}:{src[1]}",
            "sys_id": sys_id,
        }
        if control.action == ControlAction.UNBLOCK_SENDER:
            removed = self._blocks.get(src, {}).pop(sys_id, None)
            if src in self._blocks and not self._blocks[src]:
                del self._blocks[src]
            self.metrics.inc("control_applied_total")
            log.info("unblocked sender" if removed else "unblock for unknown block", extra=extra)
            return "unblocked"
        if src in self.protected:
            self.metrics.inc("control_rejected_total")
            log.warning("refused to block a protected endpoint (GCS or drone)", extra=extra)
            return "refused_protected"
        if control.expires_at <= now:
            log.info("ignored expired block", extra=extra)
            return "expired"
        self._blocks.setdefault(src, {})[sys_id] = Block(
            str(control.control_id), str(control.approval_id), src, sys_id, control.expires_at
        )
        self.metrics.inc("control_applied_total")
        log.warning("blocking sender", extra=extra | {"expires_at": control.expires_at})
        return "blocked"

    def match(
        self, src: Endpoint, sys_ids: Callable[[], Iterable[int]], now: float
    ) -> Block | None:
        """The block matching a datagram from ``src``; ``sys_ids`` is called only if needed."""
        by_sys = self._blocks.get(src)
        if not by_sys:
            return None
        for sys_id in sys_ids():
            block = by_sys.get(sys_id)
            if block is None:
                continue
            if block.expires_at <= now:
                del by_sys[sys_id]
                if not by_sys:
                    del self._blocks[src]
                log.info("block expired", extra={"control_id": block.control_id})
                continue
            return block
        return None

    def record_drop(self, block: Block) -> None:
        block.dropped += 1
        block.dropped_since_log += 1
        self.metrics.inc("blocked_total")
        if block.dropped == 1:
            log.warning("dropped packet from blocked sender", extra=self._drop_extra(block))
        else:
            log.debug("dropped packet from blocked sender", extra=self._drop_extra(block))

    def log_drop_summary(self) -> None:
        """Called every second: one info line per block that dropped packets since the last call."""
        for by_sys in self._blocks.values():
            for block in by_sys.values():
                if block.dropped_since_log:
                    log.info(
                        "blocked sender drop summary",
                        extra=self._drop_extra(block) | {"dropped_last_s": block.dropped_since_log},
                    )
                    block.dropped_since_log = 0

    def purge(self, now: float) -> None:
        for src in list(self._blocks):
            for sys_id in [s for s, b in self._blocks[src].items() if b.expires_at <= now]:
                del self._blocks[src][sys_id]
            if not self._blocks[src]:
                del self._blocks[src]

    @staticmethod
    def _drop_extra(block: Block) -> dict[str, Any]:
        return {
            "control_id": block.control_id,
            "approval_id": block.approval_id,
            "src": f"{block.src[0]}:{block.src[1]}",
            "sys_id": block.sys_id,
            "dropped_total": block.dropped,
        }


class ControlConsumer:
    """Reads mav:control from the start (rebuilds state after a restart), then follows it.

    Every sensor needs every control entry, so this is a plain XREAD, not a consumer group. If
    Redis is unavailable, existing blocks keep being enforced until they expire.

    The blocking XREAD runs about once a second, so its outcome also drives ``redis_up`` (and so
    ``/readyz``): the sensor is ready as soon as Redis answers, before any traffic, and an outage
    shows within a second even when nothing is published. The latest Redis operation, read or
    publish, wins.
    """

    def __init__(
        self,
        redis: Any,
        blocklist: Blocklist,
        clock: Callable[[], float],
        metrics: Metrics,
        block_ms: int = 1000,
    ) -> None:
        self.redis = redis
        self.blocklist = blocklist
        self.clock = clock
        self.metrics = metrics
        self.block_ms = block_ms
        self.last_id = "0-0"

    def handle(self, entry_id: str, fields: dict[Any, Any]) -> str:
        self.last_id = entry_id
        try:
            control = streams.decode_entry(Control, fields)
        except (ValidationError, ValueError) as exc:
            self.metrics.inc("control_rejected_total")
            log.error(
                "invalid mav:control entry ignored",
                extra={"entry_id": entry_id, "error": str(exc)[:300]},
            )
            return "invalid"
        return self.blocklist.apply(control, self.clock())

    async def poll_once(self) -> int:
        resp = await self.redis.xread(
            {streams.CONTROL: self.last_id}, count=100, block=self.block_ms
        )
        n = 0
        for _stream, entries in resp or []:
            for entry_id, fields in entries:
                eid = entry_id.decode() if isinstance(entry_id, bytes) else entry_id
                self.handle(eid, fields)
                n += 1
        return n

    async def run(self, stop: asyncio.Event) -> None:
        backoff = 0.5
        while not stop.is_set():
            try:
                await self.poll_once()
                backoff = 0.5
                if not self.metrics.redis_up:
                    log.info("Redis available: following mav:control")
                self.metrics.redis_up = True
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # Redis down: keep enforcing current blocks
                self.metrics.inc("redis_errors_total")
                self.metrics.redis_up = False
                log.warning("control consumer: Redis unavailable", extra={"error": str(exc)[:200]})
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=backoff)
                backoff = min(backoff * 2, 2.0)
