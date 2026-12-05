"""The inference service: ``mav:messages`` -> InferenceEngine -> ``mav:alerts`` (FR-23).

* Reads with a consumer group (``ml``), so a restart resumes where it stopped: pending entries
  (delivered but not acknowledged) are re-processed first. Alert IDs are deterministic, so a
  re-processed entry re-publishes the *same* alert (at-least-once; consumers upsert by alert_id).
* Entries are acknowledged only after the alerts they caused are published.
* When the stream is idle, windows are still closed on the wall clock (capture time is the sensor's
  clock on the same host), so an attack that ends with silence is still scored.
* Malformed entries are counted, logged and acknowledged (never block the stream).
* Admin settings (ADR-0008): every ``ML_SETTINGS_POLL_S`` the latest ``mav:settings`` snapshot is
  read and, if new, applied between two batches - no restart. Every replica reads it (no consumer
  group: a settings change is a broadcast). An invalid snapshot is counted, logged and ignored; the
  settings in force stay.
* ``/healthz``, ``/readyz`` and ``/metrics`` (Prometheus text) on ``ML_METRICS_PORT``.
"""

from __future__ import annotations

import json
import logging
import signal
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from pydantic import ValidationError

from dronenet_common import Alert, DetectionSettings, MavMessage, streams
from ml.bundle import ModelBundle
from ml.config import MlConfig
from ml.engine import InferenceEngine
from ml.io import Msg

log = logging.getLogger("ml.service")
IDLE_GRACE_S = 0.05  # close windows this long after their end when no message arrives


class Metrics:
    def __init__(self) -> None:
        self.counters: Counter[str] = Counter()
        self.latencies: list[float] = []  # per-window inference ms (bounded below)
        self.redis_up = False
        self.model_version = ""
        self.settings: dict[str, Any] = {}  # InferenceEngine.active_settings()
        self.lock = threading.Lock()

    def add_latencies(self, values: list[float]) -> None:
        with self.lock:
            self.latencies.extend(values)
            if len(self.latencies) > 10_000:
                del self.latencies[: len(self.latencies) - 10_000]

    def quantile(self, q: float) -> float:
        with self.lock:
            if not self.latencies:
                return 0.0
            s = sorted(self.latencies)
        return s[min(len(s) - 1, int(q * len(s)))]

    def render(self, engine_stats: Counter[str]) -> str:
        lines = []
        for name, value in sorted({**self.counters, **engine_stats}.items()):
            metric = f"ml_{name}_total"
            lines += [f"# TYPE {metric} counter", f"{metric} {value}"]
        for q in (0.5, 0.95, 0.99):
            lines.append(f'ml_window_inference_ms{{quantile="{q}"}} {self.quantile(q):.3f}')
        lines.append(f"ml_redis_up {int(self.redis_up)}")
        lines.append(f'ml_model_info{{model_version="{self.model_version}"}} 1')
        st = self.settings
        if st:
            lines.append("# TYPE ml_threshold gauge")
            lines += [
                f'ml_threshold{{name="{k}"}} {v}' for k, v in sorted(st["thresholds"].items())
            ]
            lines.append("# TYPE ml_attack_threshold gauge")
            lines += [
                f'ml_attack_threshold{{attack_type="{k}"}} {v}'
                for k, v in sorted(st["attack_thresholds"].items())
            ]
            lines.append("# TYPE ml_rule_enabled gauge")
            lines += [
                f'ml_rule_enabled{{rule="{k}"}} {int(v)}' for k, v in sorted(st["rules"].items())
            ]
            lines.append(f'ml_settings_info{{settings_id="{st["settings_id"] or "none"}"}} 1')
        return "\n".join(lines) + "\n"


def serve_health(cfg: MlConfig, metrics: Metrics, engine: InferenceEngine) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/healthz":
                self._send(200, "application/json", json.dumps({"status": "ok"}))
            elif self.path == "/readyz":
                ok = metrics.redis_up
                body = json.dumps(
                    {
                        "ready": ok,
                        "redis": ok,
                        "model": metrics.model_version,
                        "settings_id": metrics.settings.get("settings_id"),
                    }
                )
                self._send(200 if ok else 503, "application/json", body)
            elif self.path == "/metrics":
                self._send(200, "text/plain; version=0.0.4", metrics.render(engine.stats))
            else:
                self._send(404, "application/json", json.dumps({"error": "not found"}))

        def _send(self, status: int, ctype: str, body: str) -> None:
            data = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: Any) -> None:  # quiet
            return

    server = ThreadingHTTPServer((cfg.metrics_host, cfg.metrics_port), Handler)
    threading.Thread(target=server.serve_forever, name="health", daemon=True).start()
    return server


def load_bundle(cfg: MlConfig) -> ModelBundle:
    if cfg.model_uri:
        from ml.tracking import fetch_bundle

        path = fetch_bundle(cfg.model_uri, cfg.model_dir, tracking_uri=cfg.mlflow_tracking_uri)
        return ModelBundle.load(path)
    return ModelBundle.load(cfg.model_dir)


def _id_key(sid: str) -> tuple[int, int]:
    ms, _, n = sid.partition("-")
    return int(ms), int(n or 0)


class Service:
    def __init__(self, cfg: MlConfig, redis_client: Any, bundle: ModelBundle) -> None:
        self.cfg = cfg
        self.r = redis_client
        self.engine = InferenceEngine(bundle, cfg)
        self.metrics = Metrics()
        self.metrics.model_version = bundle.model_version
        self.metrics.settings = self.engine.active_settings()
        self.stop = threading.Event()
        self.settings_seen: str | None = None  # newest mav:settings entry ID looked at
        self.next_settings_poll = 0.0
        # Alerts the engine produced but Redis has not taken yet (kept across a Redis outage), and
        # the newest entry the engine has seen: a pending re-read after an outage must not feed the
        # same messages to the engine twice (its windows would count them twice).
        self.unsent: list[Alert] = []
        self.processed_upto: tuple[int, int] = (-1, -1)

    def ensure_group(self) -> None:
        try:
            self.r.xgroup_create(streams.MESSAGES, self.cfg.consumer_group, id="$", mkstream=True)
        except Exception as e:
            if "BUSYGROUP" not in str(e):
                raise

    def publish(self, alerts: list[Alert]) -> None:
        """Queue ``alerts`` behind any still unsent and send them in order.

        Raises on a Redis error with the unsent alerts kept: they go out first once Redis is back,
        so an outage delays alerts but never loses them (while this process lives). An alert that
        grows while it waits (ADR-0004: same ``alert_id``) replaces its queued copy in place, so the
        queue is bounded by the open incidents, not by the outage's length.
        """
        for a in alerts:
            at = next((i for i, q in enumerate(self.unsent) if q.alert_id == a.alert_id), None)
            if at is None:
                self.unsent.append(a)
            else:
                self.unsent[at] = a
        while self.unsent:
            a = self.unsent[0]
            self.r.xadd(
                streams.ALERTS,
                streams.encode_entry(a),
                maxlen=self.cfg.alerts_maxlen,
                approximate=True,
            )
            self.unsent.pop(0)
            self.metrics.counters[f"alerts_published_{a.attack_type.value}"] += 1
            log.info(
                "alert",
                extra={
                    "alert_id": str(a.alert_id),
                    "attack_type": a.attack_type.value,
                    "drone_id": a.drone_id,
                    "model_version": a.model_version,
                    "evidence": len(a.evidence_msg_ids),
                },
            )

    def handle(self, entries: list[tuple[Any, dict[Any, Any]]]) -> int:
        """Process one batch of stream entries; returns how many were read."""
        alerts: list[Alert] = []
        ids = []
        for raw_id, fields in entries:
            sid = raw_id.decode() if isinstance(raw_id, bytes) else str(raw_id)
            ids.append(sid)
            key = _id_key(sid)
            if key <= self.processed_upto:  # re-read after a failed publish/ack: already counted
                continue
            self.processed_upto = key
            try:
                m = streams.decode_entry(MavMessage, fields)
            except (ValidationError, ValueError) as e:
                self.metrics.counters["messages_invalid"] += 1
                log.warning(
                    "invalid mav:messages entry",
                    extra={"entry_id": sid, "error": str(e)[:200]},
                )
                continue
            alerts += self.engine.process(Msg.from_model(sid, m))
        self.publish(alerts)
        if ids:
            self.r.xack(streams.MESSAGES, self.cfg.consumer_group, *ids)
        lat = self.engine.window_latency_ms
        if lat:
            self.metrics.add_latencies(lat)
            self.engine.window_latency_ms = []
        return len(ids)

    def read(self, start_id: str) -> list[tuple[Any, dict[Any, Any]]]:
        res = self.r.xreadgroup(
            self.cfg.consumer_group,
            self.cfg.consumer_name,
            {streams.MESSAGES: start_id},
            count=self.cfg.read_count,
            block=self.cfg.block_ms if start_id == ">" else None,
        )
        return res[0][1] if res else []

    def poll_settings(self, now: float | None = None) -> bool:
        """Apply the newest valid ``mav:settings`` snapshot if it is new; True if applied."""
        now = time.monotonic() if now is None else now
        if now < self.next_settings_poll:
            return False
        self.next_settings_poll = now + self.cfg.settings_poll_s
        # The first look scans back a little, so one bad entry does not hide the last good one.
        entries = self.r.xrevrange(
            streams.SETTINGS, "+", "-", count=1 if self.settings_seen else 50
        )
        if not entries:
            return False
        newest = entries[0][0]
        newest = newest.decode() if isinstance(newest, bytes) else str(newest)
        if newest == self.settings_seen:
            return False
        self.settings_seen = newest
        for raw_id, fields in entries:
            sid = raw_id.decode() if isinstance(raw_id, bytes) else str(raw_id)
            try:
                snapshot = streams.decode_entry(DetectionSettings, fields)
            except (ValidationError, ValueError) as e:
                self.metrics.counters["settings_invalid"] += 1
                log.error(
                    "invalid mav:settings entry ignored; the settings in force stay",
                    extra={"entry_id": sid, "error": str(e)[:200]},
                )
                continue
            self.engine.apply_settings(snapshot)
            self.metrics.settings = self.engine.active_settings()
            self.metrics.counters["settings_applied"] += 1
            log.info("detection settings applied", extra=self.metrics.settings | {"entry_id": sid})
            return True
        return False

    def run_once(self, start_id: str = ">") -> int:
        self.poll_settings()
        n = self.handle(self.read(start_id))
        # Idle (no *new* entries): close windows on the wall clock. An empty re-read of our pending
        # entries says nothing about traffic, and closing windows then would cut them short.
        if n == 0 and start_id == ">" and self.engine.latest_ts:
            self.publish(self.engine.advance(time.time() - IDLE_GRACE_S))
        return n

    def run(self) -> None:
        backoff = 0.5
        pending = True
        while not self.stop.is_set():
            try:
                if not self.metrics.redis_up:
                    self.r.ping()
                    self.ensure_group()
                    self.metrics.redis_up = True
                    pending = True
                    backoff = 0.5
                if pending:  # re-process our own unacknowledged entries first
                    pending = self.run_once("0") > 0
                else:
                    self.run_once(">")
            except Exception as e:
                self.metrics.redis_up = False
                self.metrics.counters["redis_errors"] += 1
                log.warning(
                    "redis unavailable; retrying",
                    extra={"error": str(e)[:200], "retry_s": backoff},
                )
                self.stop.wait(backoff)
                backoff = min(backoff * 2, 10.0)


def run_service(cfg: MlConfig) -> int:
    import redis

    bundle = load_bundle(cfg)
    svc = Service(cfg, redis.Redis.from_url(cfg.redis_url), bundle)
    server = serve_health(cfg, svc.metrics, svc.engine)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: svc.stop.set())
    log.info(
        "inference service started",
        extra={
            "model_version": bundle.model_version,
            "thresholds": svc.engine.thresholds,
            "settings": "applied from mav:settings when present (ADR-0008)",
            "synthetic_training_data": bundle.synthetic,
        },
    )
    try:
        svc.run()
    finally:
        server.shutdown()
    return 0
