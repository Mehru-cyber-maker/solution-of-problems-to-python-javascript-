"""Entry point: ``python -m app``. Skeleton until Phase 4 (API) and 5 (agent)."""

import json
import sys
import time

from app import __version__


def main() -> int:
    record = {
        "ts": time.time(),
        "level": "info",
        "service": "backend",
        "version": __version__,
        "msg": "skeleton: implemented in Phase 4 (API) and 5 (agent)",
    }
    print(json.dumps(record), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
