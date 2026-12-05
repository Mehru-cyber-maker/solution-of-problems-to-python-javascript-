"""UDP senders. The real one binds a socket per source port so the sensor sees the right (ip, port);
the dry-run one records what would be sent without touching the network.
"""

from __future__ import annotations

import logging
import socket
from collections.abc import Iterable
from typing import Protocol

from attacks import guard

log = logging.getLogger("attacks.sender")


def ports_in_use(host: str, ports: list[int]) -> list[int]:
    """The UDP ports in ``ports`` that another process already holds on ``host``.

    Probes by binding (without ``SO_REUSEADDR``) and closing at once, so it never keeps a port; a
    wildcard bind by PX4 or a GCS (``0.0.0.0:14550``) also makes the loopback bind fail. The answer
    can be stale by the time it is used: it chooses a mode, it does not reserve anything.
    """
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    held = []
    for port in ports:
        with socket.socket(family, socket.SOCK_DGRAM) as probe:
            try:
                probe.bind((host, port))
            except OSError:
                held.append(port)
    return held


class Sender(Protocol):
    def send(self, dest_port: int, src_port: int, data: bytes) -> None: ...
    def close(self) -> None: ...


class UdpSender:
    """Sends from a fixed source port per endpoint (bound once, reused).

    The target passes the localhost guard here, once, and every packet goes to the checked literal
    address: the host name is never resolved again, so DNS rebinding cannot move the target.
    """

    def __init__(self, host: str = "127.0.0.1", *, extra_cidrs: Iterable[str] = ()) -> None:
        self.host = guard.pinned_address(host, extra_cidrs=extra_cidrs)
        self._family = socket.AF_INET6 if ":" in self.host else socket.AF_INET
        self._socks: dict[int, socket.socket] = {}

    def _sock(self, src_port: int) -> socket.socket:
        sock = self._socks.get(src_port)
        if sock is None:
            sock = socket.socket(self._family, socket.SOCK_DGRAM)
            try:
                sock.bind((self.host, src_port))
            except OSError as exc:
                sock.close()
                raise OSError(
                    f"cannot bind attacker source port {src_port} on {self.host}: {exc}. "
                    "Is a real PX4/GCS or another run already using it?"
                ) from exc
            self._socks[src_port] = sock
        return sock

    def send(self, dest_port: int, src_port: int, data: bytes) -> None:
        self._sock(src_port).sendto(data, (self.host, dest_port))

    def close(self) -> None:
        for sock in self._socks.values():
            sock.close()
        self._socks.clear()


class DryRunSender:
    """Records sends instead of transmitting; used by ``--dry-run`` and some tests."""

    def __init__(self) -> None:
        self.sent: list[tuple[int, int, bytes]] = []

    def send(self, dest_port: int, src_port: int, data: bytes) -> None:
        self.sent.append((dest_port, src_port, data))

    def close(self) -> None:
        pass
