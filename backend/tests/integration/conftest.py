"""A private redis-server running the compose ACL users (scripts/redis_acl.sh, NFR-18).

Integration tests that run several services in-process connect each one as its own ACL user, so
the real code paths are checked against the real permissions, not only a command list.
"""

from __future__ import annotations

import os
import secrets
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.conftest import free_port

ROOT = Path(__file__).resolve().parents[3]
ACL_SCRIPT = ROOT / "scripts" / "redis_acl.sh"
ACL_USERS = ("admin", "sensor", "ml", "backend", "attacks")


def acl_env(passwords: dict[str, str]) -> dict[str, str]:
    return {f"REDIS_{u.upper()}_PASSWORD": pw for u, pw in passwords.items()}


def generate_acl(acl_file: Path, passwords: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run the compose generator exactly as the redis container does (minus the server)."""
    env = {"PATH": os.environ["PATH"], "REDIS_ACL_FILE": str(acl_file), **acl_env(passwords)}
    return subprocess.run(
        ["sh", str(ACL_SCRIPT)], env=env, capture_output=True, text=True, timeout=30, check=False
    )


@dataclass(frozen=True)
class AclRedis:
    port: int
    passwords: dict[str, str]
    acl_file: Path

    def url(self, user: str | None) -> str:
        """The REDIS_URL compose gives that service (None: no user, like a misconfigured one)."""
        if user is None:
            return f"redis://127.0.0.1:{self.port}/0"
        return f"redis://{user}:{self.passwords[user]}@127.0.0.1:{self.port}/0"


@pytest.fixture(scope="session")
def acl_redis(tmp_path_factory: pytest.TempPathFactory) -> Iterator[AclRedis]:
    for tool in ("redis-server", "sh", "sha256sum"):
        if shutil.which(tool) is None:
            pytest.skip(f"{tool} not installed")
    passwords = {u: f"{u}-{secrets.token_hex(12)}" for u in ACL_USERS}
    acl_file = tmp_path_factory.mktemp("redis-acl") / "users.acl"
    out = generate_acl(acl_file, passwords)
    assert out.returncode == 0, out.stderr
    port = free_port()
    proc = subprocess.Popen(
        [
            "redis-server",
            "--port",
            str(port),
            "--bind",
            "127.0.0.1",
            "--save",
            "",
            "--appendonly",
            "no",
            "--aclfile",
            str(acl_file),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    try:
        yield AclRedis(port, passwords, acl_file)
    finally:
        proc.terminate()
        proc.wait(timeout=10)
