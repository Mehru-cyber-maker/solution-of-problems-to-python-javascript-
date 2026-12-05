"""Monotonic-anchored wall clock (ADR-0003).

``ts`` in every contract is UTC epoch seconds. Reading ``time.time()`` per packet can jump backwards
(NTP adjustments), which would corrupt inter-arrival features. This clock samples the wall clock
once and then advances with ``time.monotonic()``: values are epoch seconds and never decrease.
"""

from __future__ import annotations

import time
from collections.abc import Callable


class AnchoredClock:
    def __init__(
        self,
        wall: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._monotonic = monotonic
        self._wall0 = wall()
        self._mono0 = monotonic()

    def now(self) -> float:
        """Epoch seconds (UTC), non-decreasing."""
        return self._wall0 + (self._monotonic() - self._mono0)
