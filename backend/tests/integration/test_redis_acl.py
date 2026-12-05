"""NFR-18: Redis ACLs. Every service connects as its own user with only the stream commands it
needs; only the sensor writes ``mav:messages`` and only the backend writes ``mav:control`` and
``mav:settings``. Runs the compose generator (scripts/redis_acl.sh) against a real redis-server.

The block-flow and full-loop tests run the real sensor, ML and backend code as these users, so
a command missing from a user's rules fails there too.
"""

from __future__ import annotations

import hashlib
import importlib.util
import stat
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import redis
import yaml

from tests.integration.conftest import ACL_USERS, ROOT, AclRedis, generate_acl

SERVICES = ("sensor", "ml", "backend", "attacks")
STREAMS = ("mav:messages", "mav:alerts", "mav:labels", "mav:control", "mav:settings", "agent:steps")


def _group(stream: str) -> Callable[[redis.Redis], Any]:
    """What a consumer does: create its group (once), read new entries, ack them."""

    def run(r: redis.Redis) -> Any:
        try:
            r.xgroup_create(stream, "acl-test", id="0", mkstream=True)
        except redis.ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise
        got = r.xreadgroup("acl-test", "c1", {stream: ">"}, count=10)
        ids = [sid for _, entries in got for sid, _ in entries]
        return r.xack(stream, "acl-test", *ids) if ids else 0

    return run


def _xadd(stream: str) -> Callable[[redis.Redis], Any]:
    return lambda r: r.xadd(stream, {"data": "{}"})


def _xrange(stream: str) -> Callable[[redis.Redis], Any]:
    return lambda r: r.xrange(stream, count=1)


def _live_hub(r: redis.Redis) -> Any:
    """The backend's /ws/live tail: where each stream ends, then XREAD from there."""
    ids = {s: r.xinfo_stream(s)["last-generated-id"] for s in STREAMS if r.exists(s)}
    return r.xread(ids, count=10, block=1)


OPS: dict[str, Callable[[redis.Redis], Any]] = {
    **{f"xadd {s}": _xadd(s) for s in STREAMS},
    **{f"read {s}": _xrange(s) for s in STREAMS},
    "follow mav:control": lambda r: r.xread({"mav:control": "0"}, count=10),  # sensor
    "latest mav:settings": lambda r: r.xrevrange("mav:settings", "+", "-", count=1),  # ml
    "group mav:messages": _group("mav:messages"),
    "group mav:alerts": _group("mav:alerts"),
    "group agent:steps": _group("agent:steps"),
    "live tail": _live_hub,
    # nobody but an operator may destroy or rewrite history, or look around
    "del mav:control": lambda r: r.delete("mav:control"),
    "xdel mav:messages": lambda r: r.xdel("mav:messages", "0-1"),
    "xtrim mav:alerts": lambda r: r.xtrim("mav:alerts", maxlen=0),
    "xgroup destroy": lambda r: r.xgroup_destroy("mav:messages", "acl-test"),
    "keys": lambda r: r.keys("*"),
    "flushall": lambda r: r.flushall(),
    "config get": lambda r: r.config_get("maxmemory"),
    "acl list": lambda r: r.acl_list(),
    "set": lambda r: r.set("mav:control:override", "1"),
    "publish": lambda r: r.publish("mav:control", "x"),
}

ALLOWED: dict[str, set[str]] = {
    "sensor": {"xadd mav:messages", "read mav:control", "follow mav:control"},
    "ml": {
        "group mav:messages",
        "xadd mav:alerts",
        "read mav:settings",
        "latest mav:settings",
        "read mav:labels",  # dataset builder
        "read mav:messages",
    },
    "backend": {
        "group mav:messages",
        "group mav:alerts",
        "group agent:steps",
        "xadd mav:control",
        "xadd mav:settings",
        "xadd agent:steps",
        "live tail",
        "follow mav:control",
        "latest mav:settings",
        *(f"read {s}" for s in STREAMS),
    },
    "attacks": {"xadd mav:labels"},
}


@pytest.fixture
def acl(acl_redis: AclRedis) -> Iterator[AclRedis]:
    """A clean server with one entry in every stream."""
    admin = redis.Redis.from_url(acl_redis.url("admin"))
    admin.flushall()
    for s in STREAMS:
        admin.xadd(s, {"data": "{}"})
    try:
        yield acl_redis
    finally:
        admin.close()


def _try(acl: AclRedis, user: str, op: str) -> bool:
    r = redis.Redis.from_url(acl.url(user))
    try:
        OPS[op](r)
        return True
    except redis.exceptions.NoPermissionError:
        return False
    finally:
        r.close()


# ── the permission matrix ────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("user", SERVICES)
def test_each_service_can_do_exactly_what_it_needs(acl: AclRedis, user: str) -> None:
    allowed = {op for op in OPS if op != "flushall" and _try(acl, user, op)}
    assert allowed == ALLOWED[user]
    assert not _try(acl, user, "flushall")


def test_each_stream_has_exactly_one_writer(acl: AclRedis) -> None:
    writers = {s: {u for u in SERVICES if _try(acl, u, f"xadd {s}")} for s in STREAMS}
    assert writers == {
        "mav:messages": {"sensor"},  # nobody can forge captured traffic
        "mav:alerts": {"ml"},
        "mav:labels": {"attacks"},
        "mav:control": {"backend"},  # nobody else can block or unblock a sender
        "mav:settings": {"backend"},  # nobody else can retune detection
        "agent:steps": {"backend"},
    }


def test_the_admin_user_can_do_everything(acl: AclRedis) -> None:
    assert all(_try(acl, "admin", op) for op in OPS if op != "flushall")


@pytest.mark.parametrize("password", [None, "wrong-password-0123456789"])
def test_no_access_without_the_right_password(acl: AclRedis, password: str | None) -> None:
    url = acl.url(None) if password is None else f"redis://sensor:{password}@127.0.0.1:{acl.port}/0"
    r = redis.Redis.from_url(url)
    with pytest.raises((redis.exceptions.AuthenticationError, redis.exceptions.ResponseError)):
        r.xadd("mav:messages", {"data": "{}"})
    r.close()


# ── the generator ────────────────────────────────────────────────────────────────────────────────
def test_the_acl_file_holds_hashes_not_passwords(acl_redis: AclRedis) -> None:
    text = acl_redis.acl_file.read_text()
    for user, pw in acl_redis.passwords.items():
        assert pw not in text
        assert f"user {user} on #{hashlib.sha256(pw.encode()).hexdigest()} " in text
    assert "user default off" in text
    assert stat.S_IMODE(acl_redis.acl_file.stat().st_mode) == 0o600


def _good() -> dict[str, str]:
    return {u: f"{u}-0123456789abcdef" for u in ACL_USERS}


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"ml": ""}, "REDIS_ML_PASSWORD is not set"),
        ({"backend": "CHANGE_ME"}, "CHANGE_ME placeholder"),
        ({"sensor": "short-pw"}, "at least 16 characters"),
        ({"attacks": "p@ss/word:0123456789"}, "may only contain"),
        ({"admin": "same-password-0123456789", "ml": "same-password-0123456789"}, "own password"),
    ],
)
def test_the_generator_refuses_weak_or_shared_passwords(
    tmp_path: Path, change: dict[str, str], message: str
) -> None:
    acl_file = tmp_path / "users.acl"
    out = generate_acl(acl_file, _good() | change)
    assert out.returncode == 2
    assert message in out.stderr
    assert not acl_file.exists()  # Redis never starts with a half-written user list
    assert not list(tmp_path.iterdir())


# ── compose wiring ───────────────────────────────────────────────────────────────────────────────
def _check_compose() -> Any:
    spec = importlib.util.spec_from_file_location(
        "check_compose", ROOT / "scripts/check_compose.py"
    )
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_compose_connects_every_service_as_its_own_user() -> None:
    mod = _check_compose()
    assert mod.check(ROOT / "docker-compose.yml") == []
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    assert set(mod.REDIS_USERS.values()) < set(ACL_USERS)
    # what the checker catches
    services["ml"]["environment"]["REDIS_URL"] = "redis://redis:6379/0"
    services["backend"]["environment"][
        "REDIS_URL"
    ] = "redis://sensor:${REDIS_SENSOR_PASSWORD:?x}@redis:6379/0"
    services["redis"]["entrypoint"] = None
    services["newcomer"] = {"environment": {"REDIS_URL": "redis://redis:6379/0"}}
    errors = mod.check_redis_acl(services)
    assert any(e.startswith("ml: REDIS_URL must connect as ACL user 'ml'") for e in errors)
    assert any(e.startswith("backend: REDIS_URL must connect as ACL user") for e in errors)
    assert any(e.startswith("redis: entrypoint") for e in errors)
    assert any(e.startswith("newcomer: uses Redis but has no ACL user") for e in errors)
