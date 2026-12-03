"""Shared test helpers: a fake Redis, free ports, and a fast (no-wait) clock/sleeper."""

from __future__ import annotations

import json
import socket
from collections.abc import Iterator

import fakeredis
import pytest

from dronenet_common import Label, streams


def free_udp_ports(n: int) -> list[int]:
    socks, ports = [], []
    for _ in range(n):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", 0))
        socks.append(s)
        ports.append(s.getsockname()[1])
    for s in socks:
        s.close()
    return ports


@pytest.fixture
def redis() -> fakeredis.FakeStrictRedis:
    return fakeredis.FakeStrictRedis()


def read_labels(redis: fakeredis.FakeStrictRedis) -> list[Label]:
    """Every mav:labels entry, decoded and contract-validated, in stream order."""
    out = []
    for _id, fields in redis.xrange(streams.LABELS):
        data = json.loads(fields[b"data"])
        out.append(Label.model_validate(data))
    return out


class NoWaitClock:
    """A clock that advances only when the runner sleeps, so scheduled runs finish instantly."""

    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += max(0.0, seconds)


@pytest.fixture
def fast_clock() -> NoWaitClock:
    return NoWaitClock()


class FakeSitl:
    """A UDP listener standing in for the proxy/SITL on one port; records datagrams received."""

    def __init__(self, port: int) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", port))
        self.sock.settimeout(0.5)
        self.port = port

    def drain(self) -> list[bytes]:
        out: list[bytes] = []
        while True:
            try:
                out.append(self.sock.recvfrom(65535)[0])
            except TimeoutError:
                return out

    def close(self) -> None:
        self.sock.close()


@pytest.fixture
def fake_sitl() -> Iterator[type[FakeSitl]]:
    """Factory that yields FakeSitl listeners and closes them at teardown."""
    made: list[FakeSitl] = []

    def make(port: int) -> FakeSitl:
        sitl = FakeSitl(port)
        made.append(sitl)
        return sitl

    yield make  # type: ignore[misc]
    for sitl in made:
        sitl.close()
