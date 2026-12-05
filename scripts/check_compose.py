#!/usr/bin/env python3
"""Compose security checks.

NFR-17: every port docker-compose.yml publishes is bound to 127.0.0.1 (none on the LAN). Checks the
short syntax ("127.0.0.1:8000:8000") and the long syntax (host_ip: 127.0.0.1).

NFR-18: Redis runs with the ACL users of scripts/redis_acl.sh, and every service that talks to
Redis connects as its own user (``redis://<user>:${REDIS_<USER>_PASSWORD...}@``), never as the
default user or another service's.
Usage: python3 scripts/check_compose.py [docker-compose.yml]   (exit code 1 on any problem)
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

LOOPBACK = "127.0.0.1"
ACL_SCRIPT = "redis_acl.sh"
# compose service -> its Redis ACL user (scripts/redis_acl.sh)
REDIS_USERS = {"sensor": "sensor", "ml": "ml", "backend": "backend"}
ACL_PASSWORDS = ("ADMIN", "SENSOR", "ML", "BACKEND", "ATTACKS")


def _env(svc: dict) -> dict[str, str]:
    env = svc.get("environment") or {}
    if isinstance(env, list):
        env = dict(item.split("=", 1) if "=" in item else (item, "") for item in env)
    return {str(k): str(v) for k, v in env.items()}


def check_redis_acl(services: dict) -> list[str]:
    errors: list[str] = []
    redis = services.get("redis") or {}
    entry = " ".join(map(str, redis.get("entrypoint") or []))
    if ACL_SCRIPT not in entry:
        errors.append(f"redis: entrypoint must run scripts/{ACL_SCRIPT} (ACL users)")
    missing = [p for p in ACL_PASSWORDS if f"REDIS_{p}_PASSWORD" not in _env(redis)]
    if missing:
        errors.append(f"redis: passwords not passed: {', '.join(missing)}")
    for name, svc in services.items():
        url = _env(svc).get("REDIS_URL")
        if url is None:
            continue
        user = REDIS_USERS.get(name)
        if user is None:
            errors.append(f"{name}: uses Redis but has no ACL user (add it to REDIS_USERS)")
            continue
        want = rf"^redis://{user}:\$\{{REDIS_{user.upper()}_PASSWORD[:?}}]"
        if not re.match(want, url):
            errors.append(f"{name}: REDIS_URL must connect as ACL user {user!r}")
    return errors


def check(path: Path) -> list[str]:
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    errors: list[str] = []
    for name, svc in (doc.get("services") or {}).items():
        for port in svc.get("ports") or []:
            if isinstance(port, dict):
                ok = port.get("host_ip") == LOOPBACK
            else:
                ok = str(port).startswith(f"{LOOPBACK}:")
            if not ok:
                errors.append(f"{name}: port {port!r} is not bound to {LOOPBACK}")
    return errors + check_redis_acl(doc.get("services") or {})


def main(argv: list[str]) -> int:
    default = Path(__file__).resolve().parents[1] / "docker-compose.yml"
    path = Path(argv[1]) if len(argv) > 1 else default
    errors = check(path)
    for e in errors:
        print(f"ERROR {e}")
    if not errors:
        print(f"{path.name}: every published port is bound to {LOOPBACK}; Redis ACL users in use")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
