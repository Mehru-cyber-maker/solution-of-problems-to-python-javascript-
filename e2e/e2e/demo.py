"""The scripted demo (``make demo``, Phase 10): normal flight, an injection attack, the alert, the
agent's explanation, the human approval, the block, and the attack stopping.

    python -m e2e.demo                     # local stack (default), the presenter approves
    python -m e2e.demo --auto              # approves by itself (rehearsals, CI smoke test)
    python -m e2e.demo --stack compose     # docker compose + PX4 SITL on this machine
    python -m e2e.demo --reset             # clean up so the demo can be run again

What it does, step by step (every number it prints is measured during the run):

1. **stack** - ``local``: Redis, the sensor proxy, ML inference and the backend as local processes
   on a throw-away database, with the harness playing the drones and the GCS (the Phase 7 e2e
   stack). ``compose``: the developer's running ``docker compose`` stack with PX4 SITL as the
   drone; the harness does not play any peer.
2. **normal flight** - legitimate traffic only; the sensor's message rate is shown, and no alert.
3. **attack** - one ``command_injection`` scenario from the Phase 3b simulator (localhost guard,
   rate cap, ``end`` label in a ``finally``) from a sender endpoint that is not blocked yet.
4. **alert** - the first alert whose evidence came from that sender: type, score, detection
   latency (label ``start`` -> alert), top features, affected components.
5. **agent** - the Sentinel run for that alert: its steps and its decision, and the pending
   approval it created (the agent never blocks by itself).
6. **approval** - the presenter approves in the web UI (Alerts page) or presses Enter here
   (approved through the API with a reason); ``--auto`` approves by itself. The backend alone
   writes ``mav:control``.
7. **block** - the ``block_sender`` control entry, and the time until the sensor applied it.
8. **traffic stops** - the same attack is sent again from the same endpoint: the sensor drops
   every frame, while legitimate traffic still flows.

Exit code 0 when every step happened as expected, 1 when a step did not, 2 when the stack could
not be started. Nothing is sent anywhere but 127.0.0.1.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import signal
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, TextIO

from attacks.dataset import PARAM_SETS
from dronenet_common import AttackType
from e2e.config import ROOT, E2eConfig, Target
from e2e.observe import Api, Streams, stream_time
from e2e.phases import metrics_snapshot
from e2e.runs import ATTACKER_SYS_BASE, AttackDriver, PlannedRun
from e2e.stack import ComposeStack, LocalStack, Service, Stack, StackError, asyncpg_dsn
from e2e.traffic import LegitTraffic

ATTACK = "command_injection"
# Demo attackers use their own port range, so a block left by an earlier run (blocks last 1 h)
# never stops the next run: each run picks the first port with no active block.
DEMO_PORTS = range(15900, 16000)
DEMO_DB_PREFIX = "sentinel_demo_"
APPROVAL_REASON = "demo: the evidence packets show an unknown sender injecting commands"
WORK_DIR = ROOT / "e2e" / ".work"


class DemoError(RuntimeError):
    """A step did not happen as expected (exit code 1)."""


# ── output ───────────────────────────────────────────────────────────────────────────────────────
@dataclass
class Narrator:
    """Prints the demo as a timed script: ``[mm:ss] step n/8  title`` then indented facts."""

    out: TextIO = sys.stdout
    t0: float = field(default_factory=time.monotonic)
    steps: int = 8
    record: list[dict[str, Any]] = field(default_factory=list)

    def clock(self) -> str:
        s = int(time.monotonic() - self.t0)
        return f"{s // 60:02d}:{s % 60:02d}"

    def step(self, n: int, title: str) -> None:
        self.record.append({"step": n, "title": title, "at": self.clock(), "facts": []})
        print(f"\n[{self.clock()}] step {n}/{self.steps}  {title}", file=self.out, flush=True)

    def fact(self, text: str) -> None:
        if self.record:
            self.record[-1]["facts"].append(text)
        print(f"           {text}", file=self.out, flush=True)


def ms(seconds: float) -> str:
    return f"{seconds * 1000:,.0f} ms"


# ── the stack ────────────────────────────────────────────────────────────────────────────────────
@dataclass
class DemoStack(LocalStack):
    """The Phase 7 local stack on fixed, documented ports so the live web UI can connect."""

    web_origin: str = "http://127.0.0.1:3000"

    def __post_init__(self) -> None:
        super().__post_init__()
        self.db_name = DEMO_DB_PREFIX + self.db_name.rsplit("_", 1)[-1]

    def service_env(self, service: Service) -> dict[str, str]:
        env = super().service_env(service)
        if service is Service.BACKEND:
            env |= {"CORS_ORIGIN": self.web_origin, "RATE_LIMIT_REFRESH_PER_MIN": "600"}
        return env


def pick_attacker_port(active_blocks: list[dict[str, Any]], ports: range = DEMO_PORTS) -> int:
    """The first demo port that no active block matches."""
    blocked = {int(b["match"]["src_port"]) for b in active_blocks if b.get("status") == "active"}
    for port in ports:
        if port not in blocked:
            return port
    raise DemoError(
        f"every demo attacker port ({ports.start}-{ports.stop - 1}) is blocked; run --reset"
    )


def demo_run(port: int, seed: int) -> PlannedRun:
    param_set = 0
    assert PARAM_SETS[AttackType(ATTACK)][param_set]  # noqa: S101 - the preset exists
    return PlannedRun(
        index=0,
        attack_type=ATTACK,
        repeat=0,
        param_set=param_set,
        seed=seed,
        target_sys_id=1,
        attacker_port=port,
        attacker_sys_id=ATTACKER_SYS_BASE + param_set,
    )


# ── waiting ──────────────────────────────────────────────────────────────────────────────────────
def poll(check: Callable[[], Any], what: str, timeout: float, every: float = 0.2) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(every)
    raise DemoError(f"timed out after {timeout:.0f} s waiting for {what}")


class Presenter:
    """Waits for Enter on the terminal (if there is one) in a background thread."""

    def __init__(self, stream: TextIO | None) -> None:
        self.line: str | None = None
        self._done = threading.Event()
        if stream is not None and stream.isatty():
            threading.Thread(target=self._read, args=(stream,), daemon=True).start()

    def _read(self, stream: TextIO) -> None:
        with contextlib.suppress(Exception):
            self.line = stream.readline()
            self._done.set()

    @property
    def pressed(self) -> bool:
        return self._done.is_set()


# ── the demo ─────────────────────────────────────────────────────────────────────────────────────
@dataclass
class Demo:
    cfg: E2eConfig
    stack: Stack
    narrator: Narrator
    auto: bool = False
    normal_s: float = 20.0
    attack_s: float = 4.0
    probe_s: float = 4.0
    approval_timeout_s: float = 600.0
    pace_s: float = 0.0
    web_url: str = "http://127.0.0.1:3000"
    play_peers: bool = True  # local stack: the harness plays the drones and the GCS
    stdin: TextIO | None = None
    api: Api = field(init=False)
    streams: Streams = field(init=False)
    legit: LegitTraffic | None = field(init=False, default=None)
    result: dict[str, Any] = field(default_factory=dict)
    _applied_before: float = field(init=False, default=0.0)

    def __post_init__(self) -> None:
        self.api = Api(self.stack.backend_url, self.stack.admin_email, self.stack.admin_password)
        self.streams = Streams(self.stack.redis_url("admin"))

    def close(self) -> None:
        if self.legit is not None:
            self.legit.stop()
        self.streams.close()
        self.api.close()

    def get(self, path: str, **params: Any) -> Any:
        r = self.api.client.get(path, params=params, headers=self.api._h())
        r.raise_for_status()
        return r.json()

    # step 2
    def normal_flight(self) -> None:
        n = self.narrator
        n.step(2, "Normal flight")
        if self.play_peers:
            self.legit = LegitTraffic(self.cfg.topology, 3600.0, seed=self.cfg.seed)
            self.legit.start()
            self.legit.mark("normal")
            drones = self.cfg.topology.drones
            n.fact(f"{drones} simulated drones and the GCS talk through the proxy")
        else:
            n.fact("PX4 SITL and the GCS talk through the proxy (start them before the demo)")
        alerts_before = len(self.streams.alerts())
        before = metrics_snapshot(self.stack.sensor_metrics_url)
        t0 = time.time()
        time.sleep(self.normal_s)
        after = metrics_snapshot(self.stack.sensor_metrics_url)
        msgs = _total(after, "sensor_published_total") - _total(before, "sensor_published_total")
        rate = msgs / max(time.time() - t0, 1e-6)
        new_alerts = len(self.streams.alerts()) - alerts_before
        n.fact(f"sensor decoded {msgs:,.0f} messages in {self.normal_s:.0f} s ({rate:,.0f}/s)")
        n.fact(f"alerts during normal flight: {new_alerts}")
        self.result["normal"] = {"messages": msgs, "rate_per_s": rate, "alerts": new_alerts}
        if msgs <= 0:
            raise DemoError("the sensor saw no traffic: is the drone (PX4 SITL) running?")

    # steps 3-4
    def attack(self) -> tuple[PlannedRun, str, float]:
        n = self.narrator
        n.step(3, "Command injection attack")
        blocks = self.get("/api/blocks", status="active", limit=200)["items"]
        run = demo_run(pick_attacker_port(blocks), self.cfg.seed + int(time.time()) % 1000)
        self.result["attacker"] = {"port": run.attacker_port, "sys_id": run.attacker_sys_id}
        n.fact(
            f"attacker 127.0.0.1:{run.attacker_port} (sys_id {run.attacker_sys_id}) sends unsigned "
            f"COMMAND_LONG to drone {run.target_sys_id} for {self.attack_s:.0f} s"
        )
        driver = AttackDriver(self.cfg, self.stack.redis_url("attacks"))
        if self.legit is not None:
            self.legit.mark("attack")
        try:
            rec = driver.execute(run, attack_s=self.attack_s)
        finally:
            driver.close()
        if rec.error:
            raise DemoError(f"the attack scenario failed: {rec.error}")
        n.fact(f"sent {rec.packets} attack frames (run {rec.run_id})")
        label_start = self._label_start(rec.run_id) or rec.wall_start

        n.step(4, "Detection: the alert (a red packet in the UI)")
        alert, published = poll(
            lambda: self._alert_for(run, rec.wall_start), "an alert for the attacker", 30
        )
        latency = published - label_start
        n.fact(f"alert {alert.alert_id}: {alert.attack_type.value}, score {alert.score:.2f}")
        n.fact(f"detection latency (label start -> alert published): {ms(latency)}")
        features = ", ".join(f"{name} {value:+.2f}" for name, value in alert.shap_top_features[:3])
        if features:
            n.fact(f"top features: {features}")
        n.fact(f"affected components: {', '.join(alert.affected_components) or '-'}")
        n.fact(f"model {alert.model_version}; evidence: {len(alert.evidence_msg_ids)} messages")
        self.result["alert"] = {
            "alert_id": str(alert.alert_id),
            "attack_type": alert.attack_type.value,
            "score": alert.score,
            "latency_ms": latency * 1000,
        }
        return run, str(alert.alert_id), label_start

    def _label_start(self, run_id: str) -> float | None:
        for label in self.streams.labels():
            if str(label.run_id) == run_id and label.phase.value == "start":
                return float(label.ts)
        return None

    def _alert_for(self, run: PlannedRun, since: float) -> tuple[Any, float] | None:
        entries = self.streams.alerts(f"{int(since * 1000) - 500}-0")
        ev = {m for e in entries for m in e.alert.evidence_msg_ids}
        msgs = self.streams.messages(ev)
        for e in entries:
            if any(
                m in msgs and msgs[m].src_port == run.attacker_port
                for m in e.alert.evidence_msg_ids
            ):
                return e.alert, e.published
        return None

    # step 5
    def agent(self, alert_id: str) -> dict[str, Any]:
        n = self.narrator
        n.step(5, "Sentinel investigates and explains")

        def pending() -> dict[str, Any] | None:
            page = self.get("/api/approvals", alert_id=alert_id, status="pending")
            agent_made = [a for a in page["items"] if a["requested_by"].startswith("agent:")]
            return agent_made[0] if agent_made else None

        approval = poll(pending, "the agent's block request", 120, every=0.5)
        run_id = approval["requested_by"].removeprefix("agent:")
        steps = self.get(f"/api/agent/runs/{run_id}/steps")
        tools = sum(1 for s in steps if s["kind"] == "tool_call")
        for s in steps:
            if s["kind"] in ("tool_call", "analysis", "decision", "approval_request", "guardrail"):
                n.fact(f"{s['kind']:<16} {s['summary']}")
        run = self.get(f"/api/agent/runs/{run_id}")
        checker = run.get("checker") or {}
        verdict = (
            f"passed ({checker.get('citations', 0)} citations, {checker.get('numbers', 0)} numbers)"
            if checker.get("ok")
            else f"FAILED {checker.get('problems')}"
        )
        n.fact(f"decision: {run.get('decision')}; citation checker {verdict}")
        n.fact(f"{tools} tool calls; analyst: {run.get('provider') or 'n/a'}")
        t = approval["target"]
        n.fact(
            f"pending approval {approval['id']}: block {t['src_ip']}:{t['src_port']} "
            f"sys_id {t['sys_id']} (target taken from the evidence packets, not from LLM text)"
        )
        self.result["agent"] = {
            "run_id": run_id,
            "decision": run.get("decision"),
            "checker_passed": bool(checker.get("ok")),
            "tool_calls": tools,
            "approval_id": approval["id"],
            "target": t,
        }
        return dict(approval)

    # step 6
    def approve(self, approval: dict[str, Any]) -> float:
        n = self.narrator
        n.step(6, "Human approval")
        aid = approval["id"]
        self._applied_before = _total(
            metrics_snapshot(self.stack.sensor_metrics_url), "sensor_control_applied_total"
        )
        if self.auto:
            self.api.approve(aid, APPROVAL_REASON)
            n.fact("--auto: approved through the API as the admin, with a reason")
            how = "auto"
        else:
            n.fact(f"approve it in the web UI: {self.web_url}/alerts  (sign in as the admin)")
            n.fact("...or press Enter here to approve through the API (type a reason first)")
            presenter = Presenter(self.stdin)

            def decided() -> str | None:
                if presenter.pressed:
                    reason = (presenter.line or "").strip() or APPROVAL_REASON
                    self.api.approve(aid, reason)
                    return "terminal"
                status = self.get(f"/api/approvals/{aid}")["status"]
                if status == "approved":
                    return "web UI"
                if status in ("rejected", "expired"):
                    raise DemoError(f"the approval was {status}: nothing is blocked")
                return None

            how = poll(decided, "the presenter's approval", self.approval_timeout_s, every=0.5)
            n.fact(f"approved ({how})")
        # The backend's own decision time: in UI mode this script only notices the approval later.
        decided_at = float(self.get(f"/api/approvals/{aid}").get("decided_at") or time.time())
        self.result["approval"] = {"how": how}
        return decided_at

    # step 7
    def block(self, approval_id: str, decided_at: float) -> None:
        n = self.narrator
        n.step(7, "Block enforced by the inline proxy")

        def control() -> Any:
            for entry_id, c in self.streams.controls():
                if str(c.approval_id) == approval_id and c.action.value == "block_sender":
                    return entry_id, c
            return None

        entry_id, c = poll(control, "the mav:control entry", 15)
        n.fact(
            f"mav:control {c.action.value} {c.match.src_ip}:{c.match.src_port} "
            f"sys_id {c.match.sys_id}, expires in {(c.expires_at - c.ts) / 60:.0f} min"
        )
        published = stream_time(entry_id) - decided_at
        poll(
            lambda: _total(
                metrics_snapshot(self.stack.sensor_metrics_url), "sensor_control_applied_total"
            )
            > self._applied_before,
            "the sensor applying the block",
            15,
            every=0.1,
        )
        applied_s = time.time() - decided_at
        n.fact(f"approval -> mav:control published: {ms(max(published, 0.0))}")
        n.fact(f"approval -> sensor applied it: {ms(applied_s)} (polled every 100 ms)")
        self.result["block"] = {"control_id": str(c.control_id), "applied_ms": applied_s * 1000}

    # step 8
    def traffic_stops(self, run: PlannedRun) -> None:
        n = self.narrator
        n.step(8, "The attack is sent again: traffic stops")
        before = metrics_snapshot(self.stack.sensor_metrics_url)
        foreign_before = self.legit.foreign_arrivals() if self.legit else 0
        legit_before = self._legit_received()
        if self.legit is not None:
            self.legit.mark("after-block")
        driver = AttackDriver(self.cfg, self.stack.redis_url("attacks"))
        try:
            probe = driver.probe(replace(run, index=1), seconds=self.probe_s)
        finally:
            driver.close()
        time.sleep(1.0)
        after = metrics_snapshot(self.stack.sensor_metrics_url)
        blocked = _total(after, "sensor_blocked_total") - _total(before, "sensor_blocked_total")
        n.fact(f"attacker sent {probe.packets} frames; the proxy dropped {blocked:,.0f}")
        out: dict[str, Any] = {"sent": probe.packets, "dropped": blocked}
        if self.legit is not None:
            delivered = self.legit.foreign_arrivals() - foreign_before
            legit = self._legit_received() - legit_before
            n.fact(f"attack frames that reached the drone or GCS: {delivered}")
            n.fact(f"legitimate frames delivered meanwhile: {legit:,} (the drone keeps flying)")
            out |= {"delivered": delivered, "legit_delivered": legit}
            ok = delivered == 0 and legit > 0
        else:
            ok = blocked >= probe.packets > 0
        self.result["after_block"] = out
        if not ok or blocked <= 0:
            raise DemoError(f"the attack was not stopped: {out}")

    def _legit_received(self) -> int:
        if self.legit is None:
            return 0
        return sum(int(p["received"]) for p in self.legit.summary().values())

    def pause(self) -> None:
        """Time for the presenter to talk over a step (``--pace``); the stack keeps running."""
        if self.pace_s > 0:
            time.sleep(self.pace_s)

    def run(self) -> dict[str, Any]:
        self.normal_flight()
        self.pause()
        run, alert_id, _ = self.attack()
        self.pause()
        approval = self.agent(alert_id)
        self.pause()
        decided_at = self.approve(approval)
        self.block(approval["id"], decided_at)
        self.pause()
        self.traffic_stops(run)
        return self.result


def _interrupt(*_: object) -> None:
    raise KeyboardInterrupt


def _total(metrics: dict[str, float], name: str) -> float:
    """Sum of a counter or gauge over all its label sets."""
    return sum(v for k, v in metrics.items() if k == name or k.startswith(name + "{"))


# ── reset ────────────────────────────────────────────────────────────────────────────────────────
def reset(cfg: E2eConfig, out: TextIO) -> int:
    """Remove what an interrupted demo can leave behind, so the next run starts clean.

    local: the demo work directories and any ``sentinel_demo_*`` database (a normal run drops its
    own). compose: unblock (as the admin, with a reason, audited) the active blocks on the demo
    attacker ports, so the stack is as it was before the demo.
    """
    removed = 0
    for d in sorted(WORK_DIR.glob("demo-*")):
        shutil.rmtree(d, ignore_errors=True)
        removed += 1
    print(f"removed {removed} demo work directories", file=out)
    if cfg.target is Target.COMPOSE:
        stack = ComposeStack(cfg, WORK_DIR / "demo-reset")
        api = Api(stack.backend_url, stack.admin_email, stack.admin_password)
        try:
            items = api.client.get(
                "/api/blocks", params={"status": "active", "limit": 200}, headers=api._h()
            ).json()["items"]
            for b in items:
                if int(b["match"]["src_port"]) in DEMO_PORTS:
                    api.client.post(
                        f"/api/blocks/{b['id']}/unblock",
                        json={"reason": "demo reset"},
                        headers=api._h(),
                    ).raise_for_status()
                    print(f"unblocked demo attacker port {b['match']['src_port']}", file=out)
        finally:
            api.close()
        shutil.rmtree(WORK_DIR / "demo-reset", ignore_errors=True)
    elif cfg.database_url:
        for name in _drop_demo_databases(cfg.database_url):
            print(f"dropped leftover database {name}", file=out)
    return 0


def _drop_demo_databases(database_url: str) -> list[str]:
    """Drop every ``sentinel_demo_*`` database (only the demo creates that prefix)."""
    import asyncio

    import asyncpg

    async def go() -> list[str]:
        conn = await asyncpg.connect(asyncpg_dsn(database_url))
        try:
            rows = await conn.fetch(
                "SELECT datname FROM pg_database WHERE datname LIKE $1", DEMO_DB_PREFIX + "%"
            )
            names = [str(r["datname"]) for r in rows]
            for name in names:
                if name.replace("_", "").isalnum():  # our own generated names only
                    await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        finally:
            await conn.close()
        return names

    return asyncio.run(go())


# ── entry point ──────────────────────────────────────────────────────────────────────────────────
@contextlib.contextmanager
def started(stack: Stack) -> Iterator[Stack]:
    try:
        stack.start()
        yield stack
    finally:
        stack.close()


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m e2e.demo", description=__doc__.split("\n")[0])
    p.add_argument("--stack", choices=("local", "compose"), default=None)
    p.add_argument("--auto", action="store_true", help="approve the block without the presenter")
    p.add_argument("--reset", action="store_true", help="clean up after a demo, then exit")
    p.add_argument("--normal-s", type=float, default=20.0, help="seconds of normal flight")
    p.add_argument("--attack-s", type=float, default=4.0)
    p.add_argument("--probe-s", type=float, default=4.0)
    p.add_argument(
        "--pace", type=float, default=0.0, help="seconds to pause after a step, to narrate it"
    )
    p.add_argument("--hold", action="store_true", help="keep the stack up until Ctrl-C at the end")
    p.add_argument("--backend-port", type=int, default=8000, help="local stack backend port")
    p.add_argument("--web-url", default="http://127.0.0.1:3000", help="the web UI (live mode)")
    p.add_argument("--result", type=Path, default=None, help="write the measured steps as JSON")
    p.add_argument(
        "--simulate-peers",
        action="store_true",
        help="compose stack: play the drones and the GCS like the local stack (no PX4 SITL needed)",
    )
    a = p.parse_args(argv)
    for name in ("normal_s", "attack_s", "probe_s"):
        if not 0 < getattr(a, name) <= 120:
            p.error(f"--{name.replace('_', '-')} must be in (0, 120]")
    if not 0 <= a.pace <= 60:
        p.error("--pace must be in [0, 60]")
    return a


def busy_udp_ports(cfg: E2eConfig, sensor: bool = True) -> list[int]:
    """The MAVLink ports the simulated drones and GCS (and, with ``sensor``, the local sensor) bind
    that something else already holds: a compose sensor, PX4 SITL, QGroundControl, an earlier
    demo."""
    t = cfg.topology
    ports = [t.gcs_port, *(t.drone_base_port + i for i in range(t.drones))]
    if sensor:
        for i in range(t.drones):
            ports += [t.listen_base_port + i, t.gcs_side_base_port + i]
    busy = []
    for port in ports:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            try:
                s.bind((t.host, port))
            except OSError:
                busy.append(port)
    return busy


def tcp_port_busy(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError:
            return True
    return False


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    env = dict(os.environ)
    if args.stack:
        env["E2E_TARGET"] = args.stack
    cfg = E2eConfig.from_env(env)
    if args.reset:
        return reset(cfg, sys.stdout)

    narrator = Narrator()
    run_dir = WORK_DIR / f"demo-{time.strftime('%Y%m%dT%H%M%S')}"
    narrator.step(1, f"Start the stack ({cfg.target.value})")
    stack: Stack
    if cfg.target is Target.LOCAL or args.simulate_peers:
        own = "the local stack" if cfg.target is Target.LOCAL else "the simulated drones and GCS"
        if busy := busy_udp_ports(cfg, sensor=cfg.target is Target.LOCAL):
            print(
                f"demo: UDP ports {', '.join(map(str, busy))} are in use, but {own} need them. "
                "Stop whatever holds them (docker compose stop sensor; PX4 SITL; QGroundControl; "
                "an earlier demo) and run it again.",
                file=sys.stderr,
            )
            return 2
    if cfg.target is Target.LOCAL and tcp_port_busy(args.backend_port):
        print(
            f"demo: port {args.backend_port} is in use, but the local stack's backend needs it. "
            "Stop the compose backend (docker compose stop backend) or pass --backend-port.",
            file=sys.stderr,
        )
        return 2
    try:
        if cfg.target is Target.COMPOSE:
            stack = ComposeStack(cfg, run_dir)
        else:
            stack = DemoStack(cfg, run_dir, web_origin=args.web_url)
            stack.backend_port = args.backend_port
    except StackError as exc:
        print(f"demo: {exc}", file=sys.stderr)
        return 2

    signal.signal(signal.SIGTERM, _interrupt)
    code = 0
    try:
        with started(stack):
            narrator.fact(f"backend {stack.backend_url}; web UI (live mode) {args.web_url}")
            if isinstance(stack, LocalStack):
                narrator.fact(f"admin sign-in: {stack.admin_email} / {stack.admin_password}")
                narrator.fact("(a throw-away account on a throw-away database, for this run only)")
            demo = Demo(
                cfg,
                stack,
                narrator,
                auto=args.auto,
                normal_s=args.normal_s,
                attack_s=args.attack_s,
                probe_s=args.probe_s,
                pace_s=args.pace,
                web_url=args.web_url,
                play_peers=cfg.target is Target.LOCAL or args.simulate_peers,
                stdin=sys.stdin,
            )
            try:
                result = demo.run()
                print(f"\n[{narrator.clock()}] demo complete", flush=True)
                if args.hold:
                    print("holding the stack for the web UI; Ctrl-C to stop", flush=True)
                    threading.Event().wait()
            except DemoError as exc:
                print(f"\n[{narrator.clock()}] demo step failed: {exc}", file=sys.stderr)
                result, code = demo.result | {"failed": str(exc)}, 1
            finally:
                demo.close()
    except StackError as exc:
        print(f"demo: the stack did not start: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\ndemo stopped", file=sys.stderr)
        return 130
    if args.result is not None:
        args.result.parent.mkdir(parents=True, exist_ok=True)
        args.result.write_text(
            json.dumps({"steps": narrator.record, "result": result}, indent=2, default=str)
        )
    if cfg.target is Target.LOCAL and not cfg.keep:
        shutil.rmtree(run_dir, ignore_errors=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
