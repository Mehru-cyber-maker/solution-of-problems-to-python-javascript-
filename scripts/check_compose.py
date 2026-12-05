#!/usr/bin/env python3
"""NFR-17: every port docker-compose.yml publishes is bound to 127.0.0.1 (none on the LAN).

Checks the short syntax ("127.0.0.1:8000:8000") and the long syntax (host_ip: 127.0.0.1).
Services on the host network (the sensor) publish no ports and are listed for information.
Usage: python3 scripts/check_compose.py [docker-compose.yml]   (exit code 1 on any problem)
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

LOOPBACK = "127.0.0.1"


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
    return errors


def main(argv: list[str]) -> int:
    default = Path(__file__).resolve().parents[1] / "docker-compose.yml"
    path = Path(argv[1]) if len(argv) > 1 else default
    errors = check(path)
    for e in errors:
        print(f"ERROR {e}")
    if not errors:
        print(f"{path.name}: every published port is bound to {LOOPBACK}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
