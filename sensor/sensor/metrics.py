"""In-process counters and latency samples, rendered in Prometheus text format."""

from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass, field

COUNTERS = {
    "forwarded_total": "Datagrams forwarded",
    "blocked_total": "Datagrams dropped by an approved block",
    "published_total": "Messages published to mav:messages",
    "publish_dropped_total": (
        "Messages not published (queue full or Redis unavailable) — forwarding unaffected"
    ),
    "decode_bad_total": "Frames published as BAD_DATA",
    "pcap_packets_total": "Packets written to PCAP",
    "pcap_dropped_total": "Packets not written to PCAP (queue full)",
    "pcap_files_uploaded_total": "PCAP files uploaded to MinIO",
    "pcap_upload_failures_total": "Failed PCAP uploads (file kept for retry)",
    "pcap_files_discarded_total": "Local PCAP files deleted because the spool was full",
    "control_applied_total": "mav:control entries applied",
    "control_rejected_total": "mav:control entries rejected (invalid or protected endpoint)",
    "redis_errors_total": "Redis errors (publisher and control consumer)",
}


@dataclass
class LatencyReservoir:
    """Fixed-size uniform sample of latencies (ms) for p50/p95/p99."""

    size: int = 10_000
    samples: list[float] = field(default_factory=list)
    seen: int = 0
    _rng: random.Random = field(default_factory=lambda: random.Random(0))  # noqa: S311 — sampling

    def add(self, value_ms: float) -> None:
        self.seen += 1
        if len(self.samples) < self.size:
            self.samples.append(value_ms)
        else:
            j = self._rng.randrange(self.seen)
            if j < self.size:
                self.samples[j] = value_ms

    def quantile(self, q: float) -> float:
        if not self.samples:
            return 0.0
        ordered = sorted(self.samples)
        return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


class Metrics:
    def __init__(self) -> None:
        self.counters: Counter[str] = Counter({name: 0 for name in COUNTERS})
        self.forward_latency = LatencyReservoir()  # receive -> sendto returned
        self.publish_latency = LatencyReservoir()  # receive -> XADD acknowledged
        self.redis_up = False

    def inc(self, name: str, value: int = 1) -> None:
        self.counters[name] += value

    def render(self) -> str:
        lines: list[str] = []
        for name, help_text in COUNTERS.items():
            metric = f"sensor_{name}"
            lines += [f"# HELP {metric} {help_text}", f"# TYPE {metric} counter"]
            lines.append(f"{metric} {self.counters[name]}")
        for label, res in (("forward", self.forward_latency), ("publish", self.publish_latency)):
            metric = f"sensor_{label}_latency_ms"
            lines += [f"# HELP {metric} {label} latency quantiles (ms)", f"# TYPE {metric} summary"]
            for q in (0.5, 0.95, 0.99):
                lines.append(f'{metric}{{quantile="{q}"}} {res.quantile(q):.4f}')
        lines += ["# TYPE sensor_redis_up gauge", f"sensor_redis_up {int(self.redis_up)}"]
        return "\n".join(lines) + "\n"
