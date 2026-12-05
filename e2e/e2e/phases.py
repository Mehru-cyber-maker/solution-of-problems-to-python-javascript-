"""The full-stack run, phase by phase (``python -m e2e run``).

1. **warmup** - legitimate traffic only, until every service has seen it.
2. **normal** - ``normal_min`` minutes of legitimate traffic only (false alarms per hour).
3. **attacks** - every planned run, each followed by a quiet gap. After the first detected run of
   each type, the admin approves the agent's block request for it and the harness re-sends that
   attack from the same endpoint (a probe): the sensor must drop it, and legitimate traffic must
   be untouched (M-7, M-8).
4. **resilience** - Redis, the backend and ML inference are stopped in turn for ``outage_s`` while
   traffic flows, then restarted; one attack after each restart checks detection recovers.
5. **load** - a flood at ``load_rate_hz`` for ``load_s`` with ``ws_clients`` WebSocket clients,
   one of them slow (NFR-7), while proxy transit, inference and fan-out are measured.
6. **settle** - wait until the backend has caught up, then check persistence (NFR-10), the agent
   reports (checker) and the control trace (M-12).

Every phase is a label on the legitimate traffic, so loss and transit are reported per phase.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import httpx

from e2e import analysis as an
from e2e import checks
from e2e.config import E2eConfig
from e2e.observe import Api, ClientLog, Streams, WsClients
from e2e.runs import AttackDriver, PlannedRun, RunRecord, plan_runs
from e2e.stack import Service, Stack
from e2e.traffic import LegitTraffic

log = logging.getLogger("e2e.phases")

PROBE_S = 2.0
WARMUP_S = 10.0
APPROVAL_WAIT_S = 20.0
CONTROL_WAIT_S = 10.0
SETTLE_TIMEOUT_S = 120.0


def metrics_snapshot(url: str) -> dict[str, float]:
    try:
        r = httpx.get(f"{url}/metrics", timeout=5)
        return an.parse_prometheus(r.text) if r.status_code == 200 else {}
    except httpx.HTTPError:
        return {}


@dataclass
class Recorder:
    """Everything the run produced, as plain data for ``report``."""

    phases: list[dict[str, Any]] = field(default_factory=list)
    runs: list[RunRecord] = field(default_factory=list)
    probes: list[dict[str, Any]] = field(default_factory=list)
    approvals: list[dict[str, Any]] = field(default_factory=list)
    resilience: list[dict[str, Any]] = field(default_factory=list)
    load: dict[str, Any] = field(default_factory=dict)
    normal_spans: list[tuple[float, float]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def phase(self, name: str, start: float, end: float, **extra: Any) -> None:
        self.phases.append({"name": name, "start": start, "end": end, **extra})


class FullRun:
    def __init__(self, cfg: E2eConfig, stack: Stack, run_dir: Path) -> None:
        self.cfg = cfg
        self.stack = stack
        self.run_dir = run_dir
        self.rec = Recorder()
        self.legit = LegitTraffic(cfg.topology, cfg.planned_s() * 1.5, seed=cfg.seed)
        self.api = Api(stack.backend_url, stack.admin_email, stack.admin_password)
        ws_url = stack.backend_url.replace("http", "ws", 1) + "/ws/live"
        self.ws = WsClients(ws_url, self.api)
        self.streams = Streams(stack.redis_url("admin"))
        self.driver = AttackDriver(cfg, stack.redis_url("attacks"))
        self.monitor: ClientLog | None = None
        self.approved_types: set[str] = set()
        self._extra_index = 100_000  # indices of probe/resilience/load windows

    # ── lifecycle ──────────────────────────────────────────────────────────────────────────────
    def __enter__(self) -> FullRun:
        self.legit.start()
        self.ws.start()
        self.monitor = self.ws.add("monitor")
        return self

    def __exit__(self, *exc: object) -> None:
        self.ws.stop()
        self.legit.stop()
        self.streams.close()
        self.driver.close()
        self.api.close()

    def _wall(self, phase: str, seconds: float) -> None:
        start = time.time()
        self.legit.mark(phase)
        time.sleep(seconds)
        self.rec.phase(phase, start, time.time())

    def _next_index(self) -> int:
        self._extra_index += 1
        return self._extra_index

    # ── phases ─────────────────────────────────────────────────────────────────────────────────
    def run(self) -> Recorder:
        self._wall("warmup", WARMUP_S)
        if self.cfg.normal_min > 0:
            start = time.time()
            self._wall("normal", self.cfg.normal_min * 60)
            self.rec.normal_spans.append((start, time.time()))
        self.attacks()
        self.resilience()
        if self.cfg.load_s > 0:
            self.load_phase()
        self.settle()
        return self.rec

    def attacks(self) -> None:
        planned = plan_runs(self.cfg)
        start = time.time()
        for i, p in enumerate(planned):
            self.legit.mark(f"attack:{p.attack_type}")
            rec = self.driver.execute(p)
            self.rec.runs.append(rec)
            self.legit.mark("gap")
            time.sleep(self.cfg.gap_s)
            if rec.error:
                self.rec.errors.append(f"run {p.scenario_id}: {rec.error}")
            elif p.attack_type not in self.approved_types and self._approve_and_probe(p, rec):
                self.approved_types.add(p.attack_type)
            if (i + 1) % len(self.cfg.attack_types) == 0:
                log.info("attack runs: %d/%d", i + 1, len(planned))
        self.rec.phase("attacks", start, time.time(), runs=len(planned))

    def _run_alert_ids(self, rec: RunRecord) -> list[str]:
        """Alert IDs whose evidence came from this run's attacker port (so far)."""
        since = f"{int(rec.wall_start * 1000) - 500}-0"
        entries = self.streams.alerts(since)
        firsts = an.first_publications(
            (str(e.alert.alert_id), e.published, e.alert) for e in entries
        )
        ev = {m for _, a in firsts.values() for m in a.evidence_msg_ids}
        msgs = self.streams.messages(ev)
        port = rec.planned.attacker_port
        return [
            aid
            for aid, (_, a) in firsts.items()
            if any(m in msgs and msgs[m].src_port == port for m in a.evidence_msg_ids)
        ]

    def _approve_and_probe(self, p: PlannedRun, rec: RunRecord) -> bool:
        """Approve the agent's block request for this run, then re-send the attack (M-7, M-8)."""
        alert_ids = set(self._run_alert_ids(rec))
        if not alert_ids:
            return False
        approval = None
        deadline = time.time() + APPROVAL_WAIT_S
        while time.time() < deadline and approval is None:
            for a in self.api.pending_approvals():
                if str(a.get("alert_id")) in alert_ids and a["requested_by"].startswith("agent:"):
                    approval = a
                    break
            if approval is None:
                time.sleep(1.0)
        if approval is None:
            try:
                why = checks.decisions_for(self.stack.database_dsn(), alert_ids)
            except Exception as exc:  # diagnostics only
                why = [{"error": f"{type(exc).__name__}: {exc}"}]
            self.rec.approvals.append(
                {
                    "attack_type": p.attack_type,
                    "run": p.index,
                    "outcome": "no agent request",
                    "agent": why,
                }
            )
            return False
        target = approval["target"]
        expected = {"src_port": p.attacker_port, "sys_id": None}
        before = metrics_snapshot(self.stack.sensor_metrics_url)
        t0 = time.time()
        out = self.api.approve(approval["id"], "e2e: approve the agent's block request")
        applied_s = None
        while time.time() - t0 < CONTROL_WAIT_S:
            now = metrics_snapshot(self.stack.sensor_metrics_url)
            if now.get("sensor_control_applied_total", 0) > before.get(
                "sensor_control_applied_total", 0
            ):
                applied_s = time.time() - t0
                break
            time.sleep(0.1)
        self.rec.approvals.append(
            {
                "attack_type": p.attack_type,
                "run": p.index,
                "approval_id": approval["id"],
                "alert_id": approval.get("alert_id"),
                "target": target,
                "target_is_attacker": target.get("src_port") == expected["src_port"],
                "published": out.get("published"),
                "applied_s": applied_s,
                "outcome": "approved",
            }
        )
        # Probe: the same attack from the same endpoint must now be dropped by the proxy.
        before = metrics_snapshot(self.stack.sensor_metrics_url)
        arrivals_before = self._attacker_arrivals(p)
        self.legit.mark(f"probe:{p.attack_type}")
        probe = self.driver.probe(replace(p, index=self._next_index()), seconds=PROBE_S)
        self.legit.mark("gap")
        time.sleep(1.0)
        after = metrics_snapshot(self.stack.sensor_metrics_url)
        self.rec.probes.append(
            {
                "attack_type": p.attack_type,
                "run": p.index,
                "probe": probe.to_json(),
                "sent": probe.packets,
                "blocked": after.get("sensor_blocked_total", 0)
                - before.get("sensor_blocked_total", 0),
                "attacker_frames_delivered": self._attacker_arrivals(p) - arrivals_before,
            }
        )
        self.rec.runs.append(probe)
        return True

    def _attacker_arrivals(self, p: PlannedRun) -> int:
        """Delivered frames that were not legitimate (only the probe sends while it runs)."""
        del p
        return self.legit.foreign_arrivals()

    def resilience(self) -> None:
        recovery = plan_runs(
            replace(self.cfg, runs_per_type=1, attack_types=("command_injection",)),
            port_offset=5000,
        )[0]
        for n, service in enumerate((Service.REDIS, Service.BACKEND, Service.ML)):
            entry: dict[str, Any] = {"service": service.value}
            start = time.time()
            self.legit.mark(f"outage:{service.value}")
            before = metrics_snapshot(self.stack.sensor_metrics_url)
            try:
                self.stack.stop_service(service)
                time.sleep(self.cfg.outage_s)
                t = time.time()
                self.stack.start_service(service)
                entry["restart_s"] = time.time() - t
            except Exception as exc:
                entry["error"] = f"{type(exc).__name__}: {exc}"
                self.rec.errors.append(f"resilience {service.value}: {entry['error']}")
            entry["outage"] = (start, time.time())
            after = metrics_snapshot(self.stack.sensor_metrics_url)
            entry["sensor_publish_dropped"] = after.get(
                "sensor_publish_dropped_total", 0
            ) - before.get("sensor_publish_dropped_total", 0)
            # Detection after the restart: one attack from a new endpoint.
            self.legit.mark(f"recovery:{service.value}")
            time.sleep(2.0)
            p = replace(
                recovery,
                index=self._next_index(),
                attacker_port=recovery.attacker_port + n,
                repeat=900 + n,
            )
            rec = self.driver.execute(p)
            self.legit.mark("gap")
            time.sleep(self.cfg.gap_s + 2.0)
            entry["recovery_run"] = rec.to_json()
            self.rec.runs.append(rec)
            self.rec.resilience.append(entry)
            self.rec.phase(f"resilience:{service.value}", start, time.time())

    def load_phase(self) -> None:
        cfg = self.cfg
        extra = [self.ws.add(f"load-{i}") for i in range(cfg.ws_clients - 2)]
        slow = self.ws.add("load-slow", slow=True)
        time.sleep(3.0)
        sensor_before = metrics_snapshot(self.stack.sensor_metrics_url)
        backend_before = metrics_snapshot(self.stack.backend_url)
        flood = plan_runs(
            replace(cfg, runs_per_type=1, attack_types=("flooding",)), port_offset=6000
        )[0]
        flood = replace(flood, index=self._next_index(), rate_hz=cfg.load_rate_hz, repeat=950)
        driver = AttackDriver(cfg, self.stack.redis_url("attacks"), max_rate_hz=cfg.load_rate_hz)
        start = time.time()
        self.legit.mark("load")
        try:
            rec = driver.execute(flood, attack_s=cfg.load_s)
        finally:
            driver.close()
        self.legit.mark("gap")
        end = time.time()
        time.sleep(3.0)
        sensor_after = metrics_snapshot(self.stack.sensor_metrics_url)
        backend_after = metrics_snapshot(self.stack.backend_url)
        self.rec.runs.append(rec)
        clients = [c for c in self.ws.logs if c is not slow]
        self.rec.load = {
            "start": start,
            "end": end,
            "rate_hz_target": cfg.load_rate_hz,
            "flood_packets": rec.packets,
            "flood_rate_hz": rec.packets / max(rec.wall_end - rec.wall_start, 1e-9),
            "run": rec.to_json(),
            "clients": [_client_summary(c, start, end) for c in clients],
            "slow_client": _client_summary(slow, start, end),
            "sensor_forwarded": sensor_after.get("sensor_forwarded_total", 0)
            - sensor_before.get("sensor_forwarded_total", 0),
            "sensor_published": sensor_after.get("sensor_published_total", 0)
            - sensor_before.get("sensor_published_total", 0),
            "sensor_publish_dropped": sensor_after.get("sensor_publish_dropped_total", 0)
            - sensor_before.get("sensor_publish_dropped_total", 0),
            # Server-side truth: a slow client reads its drop counts late (frames queue up).
            "server_dropped": _delta(backend_before, backend_after, "backend_ws_messages_dropped"),
            "server_disconnects": _delta(backend_before, backend_after, "backend_ws_disconnects"),
        }
        self.ws.remove_all_but(self.monitor)  # type: ignore[arg-type]
        del extra
        self.rec.phase("load", start, end)

    def settle(self) -> None:
        """Wait until the backend has stored everything on ``mav:messages`` (or time out)."""
        start = time.time()
        self.legit.mark("settle")
        target = int(self.streams.client.xlen("mav:messages"))
        stored = 0
        while time.time() - start < SETTLE_TIMEOUT_S:
            stored = checks.message_count(self.stack.database_dsn())
            if stored >= target:
                break
            time.sleep(2.0)
        self.rec.phase("settle", start, time.time(), stream=target, stored=stored)


def _delta(before: dict[str, float], after: dict[str, float], prefix: str) -> float:
    """Increase of every series of a counter (all label sets) between two snapshots."""
    return sum(
        v - before.get(k, 0.0)
        for k, v in after.items()
        if k.startswith(prefix) and "_created" not in k  # skip prometheus_client timestamps
    )


def _client_summary(c: ClientLog, start: float, end: float) -> dict[str, Any]:
    during = [t for t in c.arrivals if start <= t <= end]
    gaps = an.frame_intervals_ms(during)
    return {
        "name": c.name,
        "slow": c.slow,
        "frames": len(during),
        "interval_ms": an.pcts(gaps),
        "within_20ms_share": (sum(80 <= g <= 120 for g in gaps) / len(gaps)) if gaps else None,
        "dropped_total": c.dropped,
        "messages_total": c.messages,
        "reconnects": c.reconnects,
        "errors": c.errors[:3],
    }
