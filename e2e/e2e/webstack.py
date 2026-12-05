"""The real stack for the web e2e (Phase 8c-2): Redis and the backend as local processes, with one
seeded command-injection attack, for Playwright to drive a live-mode build of the web UI against.

    python -m e2e.webstack --backend-port 18080 --ready-port 18081 --web-origin http://127.0.0.1:3300

What it does, in order:
1. starts Redis (ACL users) and the backend on a throw-away database (``E2E_DATABASE_URL`` or
   ``TEST_DATABASE_URL``), with ``CORS_ORIGIN`` set to the web origin and the offline reference
   analyst as the LLM (no API key, no network);
2. creates an analyst account next to the bootstrap admin;
3. publishes a few drone frames and three unsigned COMMAND_LONG frames from an unknown sender
   (127.0.0.1:14999, sys_id 42) to ``mav:messages``, waits until the backend has stored them, then
   publishes the alert that cites them to ``mav:alerts``, as the ML service would;
4. waits until the Sentinel agent has investigated and asked for an approval to block the sender;
5. serves ``GET /state`` on the ready port (URLs, accounts, alert and approval IDs) until stopped.

The seeded traffic is data written to Redis on this machine: nothing is sent to a drone or over a
network.
"""

from __future__ import annotations

import argparse
import json
import secrets
import signal
import sys
import threading
import time
import urllib.request
import uuid
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import redis

from dronenet_common.models import Alert, MavMessage
from dronenet_common.streams import ALERTS, MESSAGES, encode_entry
from e2e.config import E2eConfig
from e2e.stack import LocalStack, Service, StackError, wait_for

ATTACKER = {"ip": "127.0.0.1", "port": 14999, "sys_id": 42}
ANALYST_EMAIL = "e2e-analyst@example.com"


@dataclass
class WebStack(LocalStack):
    web_origin: str = "http://127.0.0.1:3300"

    def service_env(self, service: Service) -> dict[str, str]:
        env = super().service_env(service)
        if service is Service.BACKEND:
            env |= {
                "CORS_ORIGIN": self.web_origin,
                # 127.0.0.1 is a secure context for browsers, so the cookie stays Secure here too.
                "REFRESH_COOKIE_SECURE": "true",
                "RATE_LIMIT_REFRESH_PER_MIN": "600",
            }
        return env


def _api(base: str, method: str, path: str, token: str | None = None, body: Any = None) -> Any:
    data = None if body is None else json.dumps(body).encode()
    url = f"{base}{path}"  # the backend this module started on 127.0.0.1
    req = urllib.request.Request(url, data=data, method=method)  # noqa: S310 - local URL
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310 - local URL
        raw = r.read()
    return json.loads(raw) if raw else None


def _status(base: str, path: str, token: str) -> int:
    try:
        _api(base, "GET", path, token)
        return 200
    except urllib.error.HTTPError as e:
        return e.code


def seed(stack: WebStack) -> dict[str, Any]:
    base = stack.backend_url
    admin = _api(
        base,
        "POST",
        "/api/auth/login",
        body={"email": stack.admin_email, "password": stack.admin_password},
    )["access_token"]
    analyst_password = secrets.token_urlsafe(18)
    _api(
        base,
        "POST",
        "/api/users",
        admin,
        {"email": ANALYST_EMAIL, "password": analyst_password, "role": "analyst"},
    )

    topo = stack.topology
    r = redis.Redis.from_url(stack.redis_url("admin"), decode_responses=True)
    now = time.time()

    def publish(**fields: Any) -> str:
        msg = MavMessage.model_validate({"schema_version": 1, **fields})
        return str(r.xadd(MESSAGES, encode_entry(msg)))  # type: ignore[arg-type]

    drone_port = topo.drone_base_port
    for i in range(5):  # the drone's own heartbeat, so the drone is known
        publish(
            ts=now - 3 + i * 0.5,
            drone_id=1,
            src_ip=topo.host,
            src_port=drone_port,
            dst_port=topo.gcs_port,
            sys_id=1,
            comp_id=1,
            seq=i,
            msg_id=0,
            msg_type="HEARTBEAT",
            length=9,
            signed=False,
            payload={"type": 2, "autopilot": 12, "base_mode": 81, "system_status": 4},
            direction="drone_to_gcs",
        )
    evidence = [
        publish(
            ts=now - 0.6 + i * 0.2,
            drone_id=1,
            src_ip=ATTACKER["ip"],
            src_port=ATTACKER["port"],
            dst_port=drone_port,
            sys_id=ATTACKER["sys_id"],
            comp_id=1,
            seq=i,
            msg_id=76,
            msg_type="COMMAND_LONG",
            length=33,
            signed=False,
            payload={"target_system": 1, "target_component": 1, "command": 400, "param1": 0.0},
            direction="gcs_to_drone",
        )
        for i in range(3)
    ]
    wait_for(
        lambda: all(_status(base, f"/api/messages/{m}", admin) == 200 for m in evidence),
        "the backend storing the evidence messages",
        timeout=60,
    )

    alert_id = str(uuid.uuid4())
    alert = Alert.model_validate(
        {
            "schema_version": 1,
            "alert_id": alert_id,
            "ts": now,
            "drone_id": 1,
            "attack_type": "command_injection",
            "score": 0.97,
            "evidence_msg_ids": evidence,
            "shap_top_features": [["unknown_sys_id_count", 0.61], ["unsigned_command_count", 0.22]],
            "model_version": "e2e-web",
            "affected_components": ["cmp_fc"],
            "status": "open",
        }
    )
    r.xadd(ALERTS, encode_entry(alert))  # type: ignore[arg-type]

    found: dict[str, Any] = {}

    def approval_pending() -> bool:
        page = _api(base, "GET", f"/api/approvals?alert_id={alert_id}&status=pending", admin)
        if page["items"]:
            found.update(page["items"][0])
            return True
        return False

    wait_for(approval_pending, "the agent requesting an approval", timeout=120, every=1.0)
    return {
        "backend_url": base,
        "ws_url": base.replace("http://", "ws://") + "/ws/live",
        "web_origin": stack.web_origin,
        "admin": {"email": stack.admin_email, "password": stack.admin_password},
        "analyst": {"email": ANALYST_EMAIL, "password": analyst_password},
        "alert_id": alert_id,
        "approval_id": found["id"],
        "attacker": ATTACKER,
        "evidence_msg_ids": evidence,
    }


def serve_state(port: int, state: dict[str, Any]) -> ThreadingHTTPServer:
    body = json.dumps(state).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path != "/state":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m e2e.webstack", description=__doc__.split("\n")[0])
    p.add_argument("--backend-port", type=int, default=18080)
    p.add_argument("--ready-port", type=int, default=18081)
    p.add_argument("--web-origin", default="http://127.0.0.1:3300")
    p.add_argument("--run-dir", type=Path, default=Path("e2e_results") / "webstack")
    args = p.parse_args(argv)

    cfg = E2eConfig.from_env()
    stack = WebStack(cfg, args.run_dir.resolve(), services=(Service.REDIS, Service.BACKEND))
    stack.web_origin = args.web_origin
    stack.backend_port = args.backend_port

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    server = None
    try:
        stack.start()
        state = seed(stack)
        server = serve_state(args.ready_port, state)
        print(f"webstack ready: {json.dumps(state)}", flush=True)
        stop.wait()
        return 0
    except StackError as exc:
        print(f"webstack failed: {exc}", file=sys.stderr, flush=True)
        return 1
    finally:
        if server is not None:
            server.shutdown()
        stack.close()


if __name__ == "__main__":
    sys.exit(main())
