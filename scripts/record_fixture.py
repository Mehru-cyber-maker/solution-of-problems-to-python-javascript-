#!/usr/bin/env python3
"""Record live ``mav:messages`` entries from Redis into a JSONL fixture (one entry per line).

Each line is ``{"id": "<redis stream entry id>", "msg": {<mav:messages entry>}}``, the same format
as ``scripts/make_synthetic_fixture.py``. Every entry is validated against
``contracts/mav_message.schema.json`` before it is written; an invalid entry aborts the recording
(a fixture must be contract-valid).

Typical use, with PX4 SITL and the sensor running and a GCS flying (QGroundControl or
scripts/gcs_fly.py):

    python scripts/record_fixture.py --seconds 30 --out fixtures/sitl_normal_3drones.jsonl

Only record local SITL traffic. The file is capped (default 5 MB, the CI limit for fixtures/).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from redis import Redis

from dronenet_common import streams
from dronenet_common.schemas import validate


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def record(
    redis: Any,
    out: Path,
    *,
    seconds: float,
    max_bytes: int,
    start_id: str = "$",
    clock: Any = time.monotonic,
) -> tuple[int, str]:
    """Record entries newer than ``start_id`` for ``seconds``; returns (lines, stop reason)."""
    last_id, written, size = start_id, 0, 0
    deadline = clock() + seconds
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as fh:
        while (remaining := deadline - clock()) > 0:
            block_ms = max(1, int(min(remaining, 0.5) * 1000))
            resp = redis.xread({streams.MESSAGES: last_id}, count=1000, block=block_ms)
            for _stream, entries in resp or []:
                for entry_id, fields in entries:
                    last_id = _text(entry_id)
                    msg = json.loads(_text(fields.get(b"data", fields.get("data"))))
                    validate("mav_message", msg)  # raises on a contract violation
                    line = json.dumps({"id": last_id, "msg": msg}, separators=(",", ":")) + "\n"
                    if size + len(line) > max_bytes:
                        return written, "size limit reached"
                    fh.write(line)
                    size += len(line)
                    written += 1
    return written, "time limit reached"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--redis-url", default="redis://127.0.0.1:6379/0")
    ap.add_argument("--seconds", type=float, default=30.0)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--max-mb", type=float, default=5.0)
    ap.add_argument(
        "--from-start",
        action="store_true",
        help="also copy entries already in the stream (default: new only)",
    )
    args = ap.parse_args(argv)
    redis = Redis.from_url(args.redis_url)
    n, reason = record(
        redis,
        args.out,
        seconds=args.seconds,
        max_bytes=int(args.max_mb * 1024 * 1024),
        start_id="0-0" if args.from_start else "$",
    )
    print(f"wrote {n} messages to {args.out} ({reason})")
    if n == 0:
        print("no messages: is the sensor running and traffic flowing?", file=sys.stderr)
        return 1
    print("add a line for this file to fixtures/README.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
