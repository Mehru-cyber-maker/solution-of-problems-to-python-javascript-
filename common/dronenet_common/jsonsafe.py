"""Convert decoded MAVLink fields into contract-safe JSON (CLAUDE.md "Data contracts").

bytes -> lowercase hex string; NaN/Inf -> null; tuples -> lists; anything else -> str.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any


def jsonsafe(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, bytes | bytearray | memoryview):
        return bytes(value).hex()
    if isinstance(value, Mapping):
        return {str(k): jsonsafe(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [jsonsafe(v) for v in value]
    return str(value)
