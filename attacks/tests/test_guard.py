"""Localhost guard (FR-11, NFR-21): only local SITL targets are ever allowed — 100% of cases."""

from __future__ import annotations

import pytest

from attacks import guard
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
    assert guard.check_target("192.168.5.5", extra_cidrs=["192.168.0.0/16"]) == ["192.168.5.5"]
    with pytest.raises(TargetNotAllowedError, match="non-private"):
        guard.check_target("8.8.8.8", extra_cidrs=["8.0.0.0/8"])


def test_hostname_resolving_to_a_public_address_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(guard, "resolve_addresses", lambda host: ["127.0.0.1", "203.0.113.7"])
    with pytest.raises(TargetNotAllowedError, match=r"203\.0\.113\.7"):
        guard.check_target("sneaky.example.com")


def test_unresolvable_host_is_refused() -> None:
    with pytest.raises(TargetNotAllowedError, match="cannot resolve"):
        guard.check_target("no-such-host.invalid")
