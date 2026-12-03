"""Entry point: ``python -m attacks``. Skeleton until Phase 3b."""

import json
import sys
import time

from attacks import __version__


def main() -> int:
    record = {
        "ts": time.time(),
        "level": "info",
        "service": "attacks",
        "version": __version__,
        "msg": "skeleton: implemented in Phase 3b",
    }
    print(json.dumps(record), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
