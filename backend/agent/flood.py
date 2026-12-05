"""The flood response policy (ADR-0016): a *sustained* flood may be blocked, a short burst is not.

A flood is measured, never guessed: ``get_traffic_stats`` counts each endpoint's messages per whole
second (capture time) and reports ``flood_s``, the longest run of consecutive seconds in which the
endpoint sent at least ``rate_per_s`` messages. A flood is *sustained* when ``flood_s`` reaches
``sustained_s``. With 1 s buckets, a burst shorter than ``sustained_s - 1`` seconds can never reach
that, wherever it falls on the second boundaries.

The agent holds the automatic investigation of a ``flooding`` alert for ``hold_s`` seconds after
the alert (detection itself is not delayed), and its traffic statistics run to ``alert.ts +
hold_s``, so a flood that keeps going is visible as one when the decision is made.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

FLOODING = "flooding"


@dataclass(frozen=True)
class FloodPolicy:
    rate_per_s: float = 20.0  # an outside endpoint at or above this many messages/s is flooding
    sustained_s: int = 3  # ... for at least this many consecutive whole seconds: sustained
    hold_s: float = 4.0  # wait this long after a flooding alert before investigating it

    def validate(self) -> None:
        if self.rate_per_s <= 0:
            raise ValueError("AGENT_FLOOD_RATE_PER_S must be > 0")
        if self.sustained_s < 2:
            raise ValueError("AGENT_FLOOD_SUSTAINED_S must be >= 2 (whole seconds)")
        if self.hold_s < self.sustained_s:
            raise ValueError("AGENT_FLOOD_HOLD_S must be >= AGENT_FLOOD_SUSTAINED_S")

    def stats_until(self, attack_type: str, alert_ts: float) -> float:
        """Where an investigation's traffic statistics end: later for a held flooding alert."""
        return alert_ts + self.hold_s if attack_type == FLOODING else alert_ts


def longest_flood_run(per_second: Mapping[int, int], rate_per_s: float) -> int:
    """The longest run of consecutive whole seconds with at least ``rate_per_s`` messages."""
    best = run = 0
    prev: int | None = None
    for second in sorted(per_second):
        if per_second[second] >= rate_per_s:
            run = run + 1 if prev is not None and second == prev + 1 and run else 1
            best = max(best, run)
        else:
            run = 0
        prev = second
    return best


def sustained_flooders(
    endpoints: Iterable[Mapping[str, Any]], policy: FloodPolicy
) -> frozenset[tuple[str, int]]:
    """Outside endpoints in a ``get_traffic_stats`` result that kept the flood rate long enough."""
    return frozenset(
        (str(e["src_ip"]), int(e["src_port"]))
        for e in endpoints
        if not e.get("known", False) and int(e.get("flood_s", 0)) >= policy.sustained_s
    )
