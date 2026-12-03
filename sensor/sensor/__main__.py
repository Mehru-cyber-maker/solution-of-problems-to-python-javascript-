"""Run the sensor: ``python -m sensor`` (configuration from environment, see .env.example)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal

from redis.asyncio import Redis

from dronenet_common.clock import AnchoredClock
from dronenet_common.logs import setup_logging
from sensor.config import SensorConfig
from sensor.control import Blocklist, ControlConsumer
from sensor.decode import Decoder, RawPacket
from sensor.health import serve_health
from sensor.metrics import Metrics
from sensor.pcap import PcapRecorder, minio_uploader
from sensor.proxy import Proxy
from sensor.publisher import Publisher

log = logging.getLogger("sensor")


async def _periodic(
    stop: asyncio.Event, blocklist: Blocklist, metrics: Metrics, clock: AnchoredClock
) -> None:
    tick = 0
    while not stop.is_set():
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=1.0)
        blocklist.log_drop_summary()
        blocklist.purge(clock.now())
        tick += 1
        if tick % 10 == 0:
            log.info(
                "sensor stats",
                extra={
                    **dict(metrics.counters),
                    "forward_latency_ms_p50": round(metrics.forward_latency.quantile(0.5), 4),
                    "forward_latency_ms_p99": round(metrics.forward_latency.quantile(0.99), 4),
                    "publish_latency_ms_p95": round(metrics.publish_latency.quantile(0.95), 2),
                    "redis_up": metrics.redis_up,
                },
            )


async def run(cfg: SensorConfig, stop: asyncio.Event | None = None) -> None:
    stop = stop or asyncio.Event()
    clock = AnchoredClock()
    metrics = Metrics()
    redis = Redis.from_url(cfg.redis_url, socket_timeout=2, socket_connect_timeout=1)
    blocklist = Blocklist(cfg.protected_endpoints, metrics)
    publisher = Publisher(
        redis,
        Decoder(cfg.include_raw_hex),
        metrics,
        maxlen=cfg.stream_maxlen,
        queue_max=cfg.queue_max,
        batch=cfg.publish_batch,
    )
    pcap: PcapRecorder | None = None
    if cfg.pcap_enabled:
        uploader = (
            minio_uploader(
                cfg.minio_endpoint, cfg.minio_access_key, cfg.minio_secret_key, cfg.minio_bucket
            )
            if cfg.minio_access_key
            else None
        )
        pcap = PcapRecorder(
            cfg.pcap_dir,
            metrics,
            uploader,
            rotate_s=cfg.pcap_rotate_s,
            rotate_bytes=cfg.pcap_rotate_bytes,
            max_local_files=cfg.pcap_max_local_files,
        )
        pcap.start()

    def on_packet(pkt: RawPacket) -> None:
        publisher.offer(pkt)
        if pcap is not None:
            pcap.offer(pkt.data, pkt.ts, pkt.src, pkt.dst)

    proxy = Proxy(cfg, blocklist, on_packet, metrics, clock)
    await proxy.start()
    control = ControlConsumer(redis, blocklist, clock.now, metrics)
    health = await serve_health(
        cfg.metrics_host,
        cfg.metrics_port,
        metrics,
        lambda: {"proxy": proxy.started, "redis": metrics.redis_up},
    )

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):  # Windows
            loop.add_signal_handler(sig, stop.set)

    log.info(
        "sensor started",
        extra={"drones": len(cfg.links), "redis_url": cfg.redis_url.split("@")[-1]},
    )
    tasks = [
        asyncio.create_task(publisher.run(stop), name="publisher"),
        asyncio.create_task(control.run(stop), name="control"),
        asyncio.create_task(_periodic(stop, blocklist, metrics, clock), name="periodic"),
    ]
    try:
        await stop.wait()
    finally:
        log.info("sensor stopping")
        proxy.close()
        health.close()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if pcap is not None:
            await asyncio.to_thread(pcap.stop)
        await redis.aclose()


def main() -> int:
    setup_logging("sensor", os.environ.get("LOG_LEVEL", "INFO"))
    asyncio.run(run(SensorConfig.from_env()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
