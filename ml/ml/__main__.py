"""Entry point: ``python -m ml``. Skeleton until Phase 3c."""

import json
import sys
import time

from ml import __version__


def main() -> int:
    record = {
        "ts": time.time(),
        "level": "info",
        "service": "ml",
        "version": __version__,
        "msg": "skeleton: implemented in Phase 3c",
    }
    print(json.dumps(record), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
