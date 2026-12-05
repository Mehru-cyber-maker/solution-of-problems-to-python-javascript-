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
        self.dead_lettered = Counter(
            "backend_stream_entries_dead_lettered",
            "Entries acknowledged without being stored: the database kept refusing them",
            ["stream"],
            registry=r,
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
        self.agent_runs = Counter(
            "backend_agent_runs", "Agent runs finished", ["mode", "status", "decision"], registry=r
        )
        self.agent_run_seconds = Histogram(
            "backend_agent_run_seconds",
            "Agent run duration (alert/question to report/answer)",
            ["mode"],
            buckets=(0.5, 1, 2, 5, 10, 20, 30, 60, 120, 300),
            registry=r,
        )
        self.agent_tokens = Counter(
            "backend_agent_tokens", "LLM tokens used by the agent", ["kind"], registry=r
        )
        self.agent_checker_problems = Counter(
            "backend_agent_checker_problems",
            "Citation-checker problems left unresolved (flagged)",
            ["mode"],
            registry=r,
        )

        self.approvals = Counter(
            "backend_approvals",
            "Approval events (requested, approved, rejected, expired, refused)",
            ["event"],
            registry=r,
        )
        self.blocks = Counter(
            "backend_blocks",
            "Block events (created, unblocked, renewed, expired)",
            ["event"],
            registry=r,
        )
        self.controls_published = Counter(
            "backend_controls_published", "Entries written to mav:control", ["action"], registry=r
        )
        self.control_publish_failures = Counter(
            "backend_control_publish_failures",
            "mav:control writes that failed (the control stays queued and is retried)",
            registry=r,
        )
        self.controls_unpublished = Gauge(
            "backend_controls_unpublished", "Controls waiting in the outbox", registry=r
        )
        self.settings_published = Counter(
            "backend_settings_published", "Detection-settings snapshots written", registry=r
        )
        self.rate_limited = Counter(
            "backend_rate_limited", "Requests refused with 429", ["limit"], registry=r
        )

    def render(self) -> bytes:
        return generate_latest(self.registry)
