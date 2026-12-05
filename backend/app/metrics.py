"""Prometheus counters for ``/metrics`` (FR-40). One registry per app (tests build many apps)."""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


class Metrics:
    def __init__(self) -> None:
        r = self.registry = CollectorRegistry()
        self.http_requests = Counter(
            "backend_http_requests", "HTTP requests", ["method", "route", "status"], registry=r
        )
        self.http_latency = Histogram(
            "backend_http_request_seconds",
            "HTTP request latency",
            ["route"],
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5),
            registry=r,
        )
        self.persisted = Counter(
            "backend_stream_entries_persisted", "Stream entries written", ["stream"], registry=r
        )
        self.invalid = Counter(
            "backend_stream_entries_invalid",
            "Stream entries rejected by the contract",
            ["stream"],
            registry=r,
        )
        self.consumer_errors = Counter(
            "backend_consumer_errors", "Consumer batch failures (retried)", ["stream"], registry=r
        )
        self.persist_latency = Histogram(
            "backend_persist_seconds",
            "Batch write latency per stream",
            ["stream"],
            buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 1),
            registry=r,
        )
        self.alerts_by_type = Counter(
            "backend_alerts", "Alert entries received", ["attack_type"], registry=r
        )
        self.ws_clients = Gauge("backend_ws_clients", "Connected /ws/live clients", registry=r)
        self.ws_frames = Counter("backend_ws_frames", "Frames sent on /ws/live", registry=r)
        self.ws_dropped = Counter(
            "backend_ws_messages_dropped",
            "Messages dropped for slow /ws/live clients",
            registry=r,
        )
        self.ws_disconnects = Counter(
            "backend_ws_disconnects", "Clients closed by the server", ["reason"], registry=r
        )
        self.agent_tool_calls = Counter(
            "backend_agent_tool_calls", "Agent tool calls", ["tool", "outcome"], registry=r
        )

    def render(self) -> bytes:
        return generate_latest(self.registry)
