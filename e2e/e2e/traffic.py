"""Legitimate traffic: the harness plays PX4 (every drone) and the GCS on their real ports.

Continuous synthetic normal flight (``attacks.normal.normal_flight``, the attack runner's normal
prelude; the training data comes from ``scripts/make_labelled_dataset.py``) is sent from each
drone's own port to the proxy's drone side and from the GCS port to the proxy's GCS side. Each
sender numbers its frames with one sequence counter, as PX4 and a GCS do. The same sockets
receive what the proxy forwards, so the harness measures, for every legitimate frame:

- whether it arrived (M-8: blocks must never drop legitimate traffic; the proxy fails open);
- its **proxy transit time** (send -> forwarded copy received), per phase of the run.

Frames are matched by their exact bytes. Replayed copies of legitimate frames (the replay attack)
can arrive twice; only the first arrival counts.
"""

from __future__ import annotations

import logging
import random
import selectors
import socket
import threading
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from attacks.config import AttackConfig, Role
from attacks.normal import ScheduledSend, normal_flight
from e2e.config import Topology

log = logging.getLogger("e2e.traffic")


def attack_config(
    topology: Topology, redis_url: str, *, max_rate_hz: float = 200.0
) -> AttackConfig:
    """The simulator's port map for this topology (the same one compose gives the attacks CLI)."""
    from attacks.config import PreludeMode

    return AttackConfig(
        host=topology.host,
        drones=topology.drones,
        listen_base_port=topology.listen_base_port,
        gcs_side_base_port=topology.gcs_side_base_port,
        drone_base_port=topology.drone_base_port,
        gcs_port=topology.gcs_port,
        redis_url=redis_url,
        max_rate_hz=max_rate_hz,
        prelude_mode=PreludeMode.LIVE,  # this harness is the "real" PX4 and GCS
    )


@dataclass
class PhaseStats:
    sent: int = 0
    received: int = 0
    transit_ms: list[float] = field(default_factory=list)


@dataclass
class LegitTraffic:
    topology: Topology
    duration_s: float
    seed: int = 1
    stats: dict[str, PhaseStats] = field(default_factory=lambda: defaultdict(PhaseStats))
    restarts: list[float] = field(default_factory=list)  # wall times the schedule was regenerated
    phase: str = "warmup"
    _pending: dict[bytes, tuple[float, str]] = field(default_factory=dict)
    _arrived_by_sys: Counter[tuple[str, int]] = field(default_factory=Counter)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _stop: threading.Event = field(default_factory=threading.Event)
    _socks: dict[int, socket.socket] = field(default_factory=dict)
    _threads: list[threading.Thread] = field(default_factory=list)

    # sockets: one per drone (its own port) and one for the GCS, bound like the real endpoints
    def _bind(self) -> None:
        ports = [self.topology.drone_base_port + i for i in range(self.topology.drones)]
        for port in [*ports, self.topology.gcs_port]:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
            s.bind((self.topology.host, port))
            s.setblocking(False)
            self._socks[port] = s

    def start(self) -> None:
        self._bind()
        self._threads = [
            threading.Thread(target=self._send_loop, name="legit-send", daemon=True),
            threading.Thread(target=self._recv_loop, name="legit-recv", daemon=True),
        ]
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(10)
        for s in self._socks.values():
            s.close()

    def mark(self, phase: str) -> None:
        """Attribute frames sent from now on to ``phase``."""
        self.phase = phase

    # sending
    def _schedule(self, rng: random.Random) -> list[ScheduledSend]:
        cfg = attack_config(self.topology, "redis://unused")
        return normal_flight(cfg, self.duration_s, rng)

    def _route(self, s: ScheduledSend) -> tuple[int, int]:
        """(source port, proxy destination port) for a scheduled legitimate frame."""
        index = s.target_sys_id - 1
        if s.role is Role.AS_DRONE:
            return self.topology.drone_base_port + index, self.topology.listen_base_port + index
        return self.topology.gcs_port, self.topology.gcs_side_base_port + index

    def _send_loop(self) -> None:
        rng = random.Random(self.seed)  # noqa: S311 - reproducible test traffic
        while not self._stop.is_set():
            sends = self._schedule(rng)
            log.info("normal flight schedule: %d frames over %.0f s", len(sends), self.duration_s)
            start = time.monotonic()
            for s in sends:
                if self._stop.is_set():
                    return
                wait = start + s.offset_s - time.monotonic()
                if wait > 0:
                    self._stop.wait(wait)
                src, dst = self._route(s)
                with self._lock:
                    if s.data not in self._pending:
                        self._pending[s.data] = (time.perf_counter(), self.phase)
                    self.stats[self.phase].sent += 1
                try:
                    self._socks[src].sendto(s.data, (self.topology.host, dst))
                except OSError as exc:  # e.g. ECONNREFUSED while the proxy restarts
                    log.debug("send failed: %s", exc)
            # Ran past the planned duration: a fresh schedule restarts seq and time_boot_ms.
            self.restarts.append(time.time())
            log.warning("normal flight schedule exhausted; starting a new one")

    # receiving
    def _recv_loop(self) -> None:
        sel = selectors.DefaultSelector()
        for port, s in self._socks.items():
            sel.register(s, selectors.EVENT_READ, port)
        while not self._stop.is_set():
            for key, _ in sel.select(timeout=0.2):
                sock: socket.socket = key.fileobj  # type: ignore[assignment]
                while True:
                    try:
                        data = sock.recv(65535)
                    except BlockingIOError:
                        break
                    except OSError:
                        break
                    now = time.perf_counter()
                    with self._lock:
                        hit = self._pending.pop(data, None)
                        if hit is not None:
                            sent_at, phase = hit
                            st = self.stats[phase]
                            st.received += 1
                            st.transit_ms.append((now - sent_at) * 1000)
                        else:
                            side = "gcs" if key.data == self.topology.gcs_port else "drone"
                            self._arrived_by_sys[(side, _src_sys_id(data))] += 1
        sel.close()

    # reading
    def arrivals_of(self, side: str, sys_id: int) -> int:
        """Non-legitimate frames received so far on one side with this source sys_id."""
        with self._lock:
            return self._arrived_by_sys[(side, sys_id)]

    def foreign_arrivals(self) -> int:
        """All non-legitimate frames received so far (attack frames the proxy forwarded)."""
        with self._lock:
            return sum(self._arrived_by_sys.values())

    def summary(self) -> dict[str, dict[str, float]]:
        with self._lock:
            return {
                name: {
                    "sent": st.sent,
                    "received": st.received,
                    "lost": st.sent - st.received,
                    "transit_ms": list(st.transit_ms),
                }
                for name, st in self.stats.items()
            }


def _src_sys_id(frame: bytes) -> int:
    if len(frame) > 5 and frame[0] == 0xFD:
        return frame[5]
    if len(frame) > 3 and frame[0] == 0xFE:
        return frame[3]
    return -1
