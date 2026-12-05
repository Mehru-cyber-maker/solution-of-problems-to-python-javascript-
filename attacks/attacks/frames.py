"""MAVLink frame building and packet scheduling for the generators.

``Encoder`` wraps one pymavlink encoder per (sys_id, comp_id) and advances ``seq`` itself
(pymavlink's ``pack()`` does not), so a generated stream has realistic increasing sequence
numbers. ``schedule`` turns a rate into reproducible, slightly jittered send offsets.
"""

from __future__ import annotations

import random
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from pymavlink.dialects.v20 import common as mav

from attacks.config import Role


@dataclass(frozen=True)
class Packet:
    """One planned datagram: when to send it, which side to inject on, the bytes, and a note."""

    offset_s: float  # seconds after the phase start
    role: Role
    data: bytes
    note: str


class Encoder:
    """A MAVLink v2 encoder for one source (sys_id, comp_id), optionally signing frames."""

    def __init__(
        self, sys_id: int, comp_id: int = 1, *, signed: bool = False, key: bytes = b""
    ) -> None:
        self.mav = mav.MAVLink(None, srcSystem=sys_id, srcComponent=comp_id)
        if signed:
            self.mav.signing.secret_key = key or (b"\x00" * 32)
            self.mav.signing.sign_outgoing = True
            self.mav.signing.link_id = 0
            self.mav.signing.timestamp = 1

    def frame(self, message: Any) -> bytes:
        """Pack ``message`` and advance the sequence counter (as a real sender would)."""
        data = bytes(message.pack(self.mav))
        self.mav.seq = (self.mav.seq + 1) % 256
        return data

    @property
    def encoder(self) -> Any:
        return self.mav


def schedule(
    rate_hz: float, duration_s: float, rng: random.Random, *, jitter: float = 0.1
) -> Iterator[float]:
    """Yield send offsets in ``[0, duration_s)`` ~``1/rate`` apart, with seeded ±``jitter`` spacing.

    Jitter keeps rates from being perfectly periodic (which a detector could exploit); a fixed
    seed keeps it reproducible. ``jitter=0`` gives exact periodic timing (used for replay at
    original speed).
    """
    if rate_hz <= 0:
        return
    period = 1.0 / rate_hz
    limit = duration_s - 1e-9  # exclude a tick that only lands on the boundary through float drift
    t = 0.0
    while t < limit:
        yield round(t, 6)
        step = period * (1.0 + rng.uniform(-jitter, jitter)) if jitter else period
        t += max(step, period * 0.01)
