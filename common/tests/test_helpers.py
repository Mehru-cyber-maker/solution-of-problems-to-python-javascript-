"""jsonsafe and the anchored clock."""

from __future__ import annotations

import math

from dronenet_common.clock import AnchoredClock
from dronenet_common.jsonsafe import jsonsafe


def test_jsonsafe_converts_bytes_nan_tuples_and_nested_values() -> None:
    value = {
        "raw": b"\x01\xff",
        "nan": math.nan,
        "inf": -math.inf,
        "ok": 1.5,
        "arr": (1, 2.0, b"\x00"),
        "nested": {"x": bytearray(b"\xab")},
        "flag": True,
        "none": None,
        "other": complex(1, 2),
        3: "int key",
    }
    assert jsonsafe(value) == {
        "raw": "01ff",
        "nan": None,
        "inf": None,
        "ok": 1.5,
        "arr": [1, 2.0, "00"],
        "nested": {"x": "ab"},
        "flag": True,
        "none": None,
        "other": "(1+2j)",
        "3": "int key",
    }


def test_anchored_clock_never_goes_backwards_when_wall_clock_jumps() -> None:
    wall = iter([1000.0])  # sampled once at start
    mono = iter([5.0, 5.5, 6.0])
    clock = AnchoredClock(wall=lambda: next(wall), monotonic=lambda: next(mono))
    assert clock.now() == 1000.5
    assert clock.now() == 1001.0
