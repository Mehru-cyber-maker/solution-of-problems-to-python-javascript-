"""Latency added by the proxy (Phase 3a acceptance: < 5 ms median; NFR-3: p99 < 20 ms).

The sensor runs as its own process (``python -m sensor``) with a real redis-server and PCAP
recording on, under the design load (3 drones, 750 msg/s total). Probe frames carry an ID in
HEARTBEAT.custom_mode; the fake GCS timestamps arrivals. The same probes sent directly (no proxy)
give the baseline; the difference is the latency the proxy adds.

Run: make -C sensor bench   (writes sensor/bench_results/latency.json)
"""

from __future__ import annotations

import asyncio
import http.client
import json
import os
import random
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from pymavlink.dialects.v20 import common as mavlink

from tests.conftest import free_udp_ports
from tests.test_integration_redis import RedisServer

pytestmark = [
    pytest.mark.bench,
    pytest.mark.skipif(shutil.which("redis-server") is None, reason="redis-server not installed"),
]

PROBES = int(os.environ.get("BENCH_PROBES", "2000"))
PROBE_HZ = 200
LOAD_MSG_S = 750  # design load: 3 drones x 250 msg/s (requirements §7)
LOAD_ID = 0xFFFFFFFF
RESULTS = Path(__file__).resolve().parents[2] / "bench_results"
OUT = RESULTS / "latency.json"


def frame(sys_id: int, custom_mode: int, seq: int) -> bytes:
    enc = mavlink.MAVLink(None, srcSystem=sys_id, srcComponent=1)
    enc.seq = seq % 256
    return bytes(enc.heartbeat_encode(2, 12, 81, custom_mode, 3).pack(enc))


def free_port_block(n: int) -> int:
    """A base port such that base..base+n-1 are all free (UDP)."""
    rng = random.Random()
    for _ in range(200):
        base = rng.randrange(20000, 60000 - n)
        socks = []
        try:
            for p in range(base, base + n):
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.bind(("127.0.0.1", p))
                socks.append(s)
            return base
        except OSError:
            continue
        finally:
            for s in socks:
                s.close()
    raise RuntimeError("no free port block")


class Gcs(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.arrivals: dict[int, float] = {}
        self.count = 0

    def datagram_received(self, data: bytes, addr: Any) -> None:
        now = time.perf_counter()
        self.count += 1
        if len(data) >= 14 and data[0] == 0xFD and data[7] == 0:  # HEARTBEAT
            probe_id = int.from_bytes(data[10:14], "little")  # custom_mode is the first field
            if probe_id != LOAD_ID:
                self.arrivals[probe_id] = now


def quantiles(values: list[float]) -> dict[str, float]:
    s = sorted(values)

    def pick(q: float) -> float:
        return s[min(len(s) - 1, int(q * len(s)))]

    return {"p50": pick(0.5), "p95": pick(0.95), "p99": pick(0.99), "max": s[-1], "n": len(s)}


async def probe(
    sock: socket.socket,
    gcs: Gcs,
    dest: tuple[str, int],
    first_id: int,
    load: list[socket.socket] | None,
    load_dests: list[tuple[str, int]] | None,
) -> list[float]:
    sent: dict[int, float] = {}
    load_per_tick = LOAD_MSG_S / PROBE_HZ
    carry = 0.0
    for i in range(PROBES):
        pid = first_id + i
        sent[pid] = time.perf_counter()
        sock.sendto(frame(1, pid, i), dest)
        if load and load_dests:
            carry += load_per_tick
            while carry >= 1:
                k = int(carry) % len(load)
                load[k].sendto(frame(k + 1, LOAD_ID, i), load_dests[k])
                carry -= 1
        await asyncio.sleep(1 / PROBE_HZ)
    await asyncio.sleep(0.5)
    return [(gcs.arrivals[p] - t) * 1000 for p, t in sent.items() if p in gcs.arrivals]


class RunningSensor:
    """redis-server + ``python -m sensor`` subprocess + fake GCS + 3 fake drone sockets."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path

    async def __aenter__(self) -> RunningSensor:
        self.redis = RedisServer(free_udp_ports(1)[0])
        self.redis.start()
        loop = asyncio.get_running_loop()
        self.gcs_tr, self.gcs = await loop.create_datagram_endpoint(
            Gcs, local_addr=("127.0.0.1", 0)
        )
        self.gcs_port = self.gcs_tr.get_extra_info("sockname")[1]
        self.listen_base = free_port_block(3)
        gcs_side_base, drone_base = free_port_block(3), free_port_block(3)
        self.drones = []
        for i in range(3):
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.bind(("127.0.0.1", drone_base + i))
            s.setblocking(False)
            self.drones.append(s)
        self.metrics_port = free_udp_ports(1)[0]
        env = os.environ | {
            "SENSOR_DRONES": "3",
            "SENSOR_LISTEN_HOST": "127.0.0.1",
            "SENSOR_LISTEN_BASE_PORT": str(self.listen_base),
            "SENSOR_GCS_SIDE_BASE_PORT": str(gcs_side_base),
            "SENSOR_DRONE_BASE_PORT": str(drone_base),
            "SENSOR_GCS_PORT": str(self.gcs_port),
            "REDIS_URL": f"redis://127.0.0.1:{self.redis.port}/0",
            "SENSOR_PCAP_DIR": str(self.tmp_path),
            "SENSOR_METRICS_PORT": str(self.metrics_port),
            "LOG_LEVEL": "WARNING",
            "SENSOR_PCAP_ENABLED": os.environ.get("BENCH_PCAP", "true"),
        }
        self.proc = subprocess.Popen([sys.executable, "-m", "sensor"], env=env)
        await asyncio.sleep(1.5)  # sensor start-up
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.proc.terminate()
        self.proc.wait(10)
        self.redis.stop()
        self.gcs_tr.close()
        for s in self.drones:
            s.close()

    def entries_added(self) -> int:
        """Entries ever added to mav:messages. Not XLEN: the stream is trimmed at ~1,000,000
        (MAXLEN ~), so XLEN stops counting after ~7 minutes at 2,250 msg/s."""
        out = subprocess.run(
            ["redis-cli", "-p", str(self.redis.port), "XINFO", "STREAM", "mav:messages"],
            capture_output=True,
            check=True,
            text=True,
        ).stdout.split()
        return int(out[out.index("entries-added") + 1])

    def metric(self, name: str) -> float:
        """A counter from the sensor's own /metrics endpoint."""
        conn = http.client.HTTPConnection("127.0.0.1", self.metrics_port, timeout=3)
        try:
            conn.request("GET", "/metrics")
            text = conn.getresponse().read().decode()
        finally:
            conn.close()
        for line in text.splitlines():
            if line.startswith(f"sensor_{name} "):
                return float(line.split()[1])
        raise KeyError(name)


async def test_proxy_added_latency(tmp_path: Path) -> None:
    async with RunningSensor(tmp_path) as rs:
        gcs, drones, listen_base = rs.gcs, rs.drones, rs.listen_base
        direct = await probe(drones[0], gcs, ("127.0.0.1", rs.gcs_port), 0, None, None)
        proxied_idle = await probe(drones[0], gcs, ("127.0.0.1", listen_base), 100_000, None, None)
        load_dests = [("127.0.0.1", listen_base + i) for i in range(3)]
        proxied_load = await probe(
            drones[0], gcs, ("127.0.0.1", listen_base), 200_000, drones, load_dests
        )

    d, idle, loaded = quantiles(direct), quantiles(proxied_idle), quantiles(proxied_load)
    added = {k: round(loaded[k] - d[k], 4) for k in ("p50", "p95", "p99")}
    result = {
        "measured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "probes": PROBES,
        "load_msg_s": LOAD_MSG_S,
        "direct_ms": d,
        "proxy_idle_ms": idle,
        "proxy_under_load_ms": loaded,
        "added_under_load_ms": added,
        "lost_probes_under_load": PROBES - loaded["n"],
    }
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    assert loaded["n"] == PROBES, "probes lost through the proxy"
    assert added["p50"] < 5.0, "Phase 3a acceptance: proxy adds < 5 ms median"
    assert added["p99"] < 20.0, "NFR-3: p99 < 20 ms"


LOAD_S = float(os.environ.get("BENCH_LOAD_S", "20"))  # NFR-6 asks for 600 s: BENCH_LOAD_S=600
LOAD_RATE = 2250  # 3x design load


async def test_throughput_3x_design_load(tmp_path: Path) -> None:
    """NFR-6: 2,250 msg/s with 0 forwarding loss and every message published (bounded queues)."""
    async with RunningSensor(tmp_path) as rs:
        dests = [("127.0.0.1", rs.listen_base + i) for i in range(3)]
        tick, sent = 0.01, 0
        per_tick = LOAD_RATE * tick
        carry, t_end = 0.0, time.perf_counter() + LOAD_S
        next_tick = time.perf_counter()
        while time.perf_counter() < t_end:
            carry += per_tick
            while carry >= 1:
                k = sent % 3
                rs.drones[k].sendto(frame(k + 1, LOAD_ID, sent), dests[k])
                sent += 1
                carry -= 1
            next_tick += tick
            await asyncio.sleep(max(0.0, next_tick - time.perf_counter()))
        elapsed = LOAD_S
        await asyncio.sleep(2.0)  # drain
        published = rs.entries_added()
        publish_dropped = rs.metric("publish_dropped_total")
        received = rs.gcs.count

    result = {
        "measured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "target_msg_s": LOAD_RATE,
        "duration_s": elapsed,
        "sent": sent,
        "forwarded_to_gcs": received,
        "published_to_redis": published,
        "publish_dropped": publish_dropped,
        "achieved_msg_s": round(sent / elapsed, 1),
    }
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "throughput.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    assert sent >= LOAD_RATE * elapsed * 0.95, "load generator could not keep up"
    assert received == sent, "forwarding loss"
    assert published == sent, "messages not published"
    assert publish_dropped == 0, "sensor counted dropped publishes"
