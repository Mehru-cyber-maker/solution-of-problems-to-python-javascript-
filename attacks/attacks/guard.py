"""Localhost guard (FR-11, NFR-21): the simulator may target ONLY the local SITL simulation.

Every target host is resolved to IP addresses and each one must fall inside an allowed network
(loopback, ``::1`` or the compose subnet). If any resolved address is out of scope, the target is
refused before a single socket is opened. This is the hard line that keeps a research simulator from
ever touching a real aircraft or a third party: it is not configurable away, only widened by the
explicit ``ATTACK_ALLOWED_CIDR`` extra (which itself must be a private/loopback range).
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Iterable

# Always allowed: IPv4 loopback, IPv6 loopback, and the compose network (docker-compose.yml subnet).
_LOOPBACK_V4 = ipaddress.ip_network("127.0.0.0/8")
_LOOPBACK_V6 = ipaddress.ip_network("::1/128")
_COMPOSE = ipaddress.ip_network("172.28.0.0/16")
DEFAULT_ALLOWED: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    _LOOPBACK_V4,
    _LOOPBACK_V6,
    _COMPOSE,
)


class TargetNotAllowedError(Exception):
    """Raised when a target does not resolve entirely inside the allowed networks."""


def _networks(
    extra_cidrs: Iterable[str] = (),
) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    nets = list(DEFAULT_ALLOWED)
    for cidr in extra_cidrs:
        cidr = cidr.strip()
        if not cidr:
            continue
        net = ipaddress.ip_network(cidr, strict=False)
        # An "extra allowed" range may only ever be private or loopback — never a public range.
        if not (net.is_private or net.is_loopback):
            raise TargetNotAllowedError(f"refusing to allow non-private network {cidr}")
        nets.append(net)
    return tuple(nets)


def resolve_addresses(host: str) -> list[str]:
    """Every IP address ``host`` resolves to (a literal IP resolves to itself)."""
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_UDP)
    # De-duplicate while keeping order deterministic for tests.
    seen: dict[str, None] = {}
    for info in infos:
        seen.setdefault(info[4][0], None)
    return list(seen)


def check_target(host: str, *, extra_cidrs: Iterable[str] = ()) -> list[str]:
    """Resolve ``host`` and confirm every address is in scope; return the addresses.

    Raises :class:`TargetNotAllowedError` if resolution fails or any address is out of scope.
    The failure is deliberately strict: a hostname that resolves to both a loopback and a public
    address (DNS rebinding) is refused, not partially accepted.
    """
    nets = _networks(extra_cidrs)
    try:
        addresses = resolve_addresses(host)
    except socket.gaierror as exc:
        raise TargetNotAllowedError(f"cannot resolve target host {host!r}: {exc}") from exc
    if not addresses:
        raise TargetNotAllowedError(f"target host {host!r} resolved to no addresses")
    for addr in addresses:
        ip = ipaddress.ip_address(addr)
        if not any(ip in net for net in nets):
            raise TargetNotAllowedError(
                f"target {host!r} resolves to {addr}, which is outside the allowed local networks "
                f"({', '.join(str(n) for n in nets)}); the simulator only targets local SITL"
            )
    return addresses
