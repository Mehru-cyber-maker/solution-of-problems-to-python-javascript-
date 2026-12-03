"""Entry point: ``python -m sensor``. Skeleton until Phase 3a."""

import json
import sys
import time

from sensor import __version__


def main() -> int:
    record = {
        "ts": time.time(),
        "level": "info",
        "service": "sensor",
        "version": __version__,
        "msg": "skeleton: implemented in Phase 3a",
    }
    print(json.dumps(record), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
