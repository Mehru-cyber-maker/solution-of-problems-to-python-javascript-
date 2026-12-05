"""Localhost guard (FR-11, NFR-21): only local SITL targets are ever allowed — 100% of cases."""

from __future__ import annotations

import pytest

from attacks import guard
from attacks import sender as sender_mod
from attacks.guard import TargetNotAllowedError

ALLOWED = ["127.0.0.1", "127.5.6.7", "::1", "172.28.0.1", "172.28.255.254"]
REFUSED = [
    "8.8.8.8",
    "1.1.1.1",
    "192.168.1.10",
    "10.0.0.5",
    "172.29.0.1",
    "::2",
    "2001:4860:4860::8888",
]


@pytest.mark.parametrize("host", ALLOWED)
def test_local_targets_are_allowed(host: str) -> None:
    assert guard.check_target(host) == [host]


@pytest.mark.parametrize("host", REFUSED)
def test_non_local_targets_are_refused(host: str) -> None:
    with pytest.raises(TargetNotAllowedError):
        guard.check_target(host)


def test_compose_subnet_is_allowed_but_adjacent_subnet_is_not() -> None:
    assert guard.check_target("172.28.42.42")
    with pytest.raises(TargetNotAllowedError, match="outside the allowed"):
        guard.check_target("172.27.0.1")


def test_extra_cidr_must_be_private() -> None:
    with pytest.raises(TargetNotAllowedError, match="non-private"):
        guard.check_target("8.8.8.8", extra_cidrs=["8.0.0.0/8"])


@pytest.mark.parametrize(
    ("cidr", "host"),
    [
        ("172.30.0.0/16", "172.30.1.2"),
        ("172.18.5.0/24", "172.18.5.9"),
        ("192.168.48.0/20", "192.168.50.1"),
    ],
)
def test_extra_cidr_may_name_a_docker_bridge_network(cidr: str, host: str) -> None:
    assert guard.check_target(host, extra_cidrs=[cidr]) == [host]


@pytest.mark.parametrize(
    "cidr",
    ["10.0.0.0/8", "10.1.0.0/16", "192.168.0.0/16", "192.168.1.0/19", "172.16.0.0/12", "fd00::/8"],
)
def test_extra_cidr_refuses_lan_ranges(cidr: str) -> None:
    """A home or office LAN can hold a real drone or GCS: only Docker bridge networks widen."""
    with pytest.raises(TargetNotAllowedError, match="Docker bridge"):
        guard.check_target("127.0.0.1", extra_cidrs=[cidr])


def test_invalid_extra_cidr_is_refused() -> None:
    with pytest.raises(TargetNotAllowedError, match="invalid network"):
        guard.check_target("127.0.0.1", extra_cidrs=["not-a-network"])


def test_pinned_address_prefers_ipv4(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(guard, "resolve_addresses", lambda host: ["::1", "127.0.0.1"])
    assert guard.pinned_address("localhost") == "127.0.0.1"


def test_sender_resolves_once_and_sends_to_the_checked_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DNS rebinding: a name that turns public after the check must not receive a packet."""
    answers = iter([["127.0.0.1"], ["203.0.113.7"]])
    calls: list[str] = []

    def resolve(host: str) -> list[str]:
        calls.append(host)
        return next(answers)

    monkeypatch.setattr(guard, "resolve_addresses", resolve)
    sent: list[tuple[bytes, tuple[str, int]]] = []

    class FakeSocket:
        def __init__(self, *_a: object) -> None: ...
        def bind(self, _addr: tuple[str, int]) -> None: ...
        def sendto(self, data: bytes, addr: tuple[str, int]) -> None:
            sent.append((data, addr))

        def close(self) -> None: ...

    monkeypatch.setattr(sender_mod.socket, "socket", FakeSocket)
    s = sender_mod.UdpSender("rebind.example.test")
    s.send(14550, 14999, b"x")
    s.send(14550, 14999, b"y")
    assert calls == ["rebind.example.test"]
    assert [addr for _d, addr in sent] == [("127.0.0.1", 14550), ("127.0.0.1", 14550)]


def test_sender_refuses_a_non_local_target() -> None:
    with pytest.raises(TargetNotAllowedError):
        sender_mod.UdpSender("8.8.8.8")


def test_hostname_resolving_to_a_public_address_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(guard, "resolve_addresses", lambda host: ["127.0.0.1", "203.0.113.7"])
    with pytest.raises(TargetNotAllowedError, match=r"203\.0\.113\.7"):
        guard.check_target("sneaky.example.com")


def test_unresolvable_host_is_refused() -> None:
    with pytest.raises(TargetNotAllowedError, match="cannot resolve"):
        guard.check_target("no-such-host.invalid")
