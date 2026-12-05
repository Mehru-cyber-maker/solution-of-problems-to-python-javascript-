"""Command line: ``python -m app <command>``.

- ``serve`` (default): run the API with uvicorn (``--migrate`` upgrades the database first).
- ``migrate`` / ``downgrade``: Alembic upgrade (default ``head``) or downgrade (default ``base``).
- ``openapi --out FILE``: write the OpenAPI document (no database or Redis needed); the web app's
  typed client is generated from it.
- ``create-user --email E --role admin|analyst``: add a user. The password is read from
  ``SENTINEL_NEW_PASSWORD`` or stdin, never from the command line (it would land in shell history).

On ``serve``, ``BOOTSTRAP_ADMIN_EMAIL``/``BOOTSTRAP_ADMIN_PASSWORD`` create the first admin if none
exists (a placeholder password is refused).

Configuration comes from the environment (``.env.example``); invalid settings exit with code 2.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import logging
import os
import sys
from collections.abc import Mapping
from pathlib import Path

from app import __version__
from app.config import PLACEHOLDER_SECRETS, BackendConfig, ConfigError

log = logging.getLogger("backend")

PLACEHOLDER = BackendConfig(
    database_url="postgresql+asyncpg://openapi@localhost/none", jwt_secret="o" * 40
)


def _config() -> BackendConfig:
    cfg = BackendConfig.from_env()
    cfg.validate()
    return cfg


def openapi_document() -> dict[str, object]:
    """The OpenAPI document; building the app opens no connection."""
    from app.main import create_app

    return create_app(PLACEHOLDER).openapi()


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from dronenet_common.logs import setup_logging

    cfg = _config()
    setup_logging("backend", cfg.log_level)
    if args.migrate:
        from app.db import migrate

        migrate.upgrade(
            cfg.database_url, timescale=cfg.timescale, retention_days=cfg.messages_retention_days
        )
    asyncio.run(bootstrap_admin(cfg, os.environ))
    from app.main import create_app

    uvicorn.run(
        create_app(cfg),
        host=cfg.host,
        port=cfg.port,
        log_config=None,  # JSON logs from setup_logging
        access_log=False,  # RequestContextMiddleware logs every request with its latency
        proxy_headers=False,
        ws="websockets",
    )
    return 0


def cmd_migrate(args: argparse.Namespace) -> int:
    from app.db import migrate

    cfg = _config()
    opts = {"timescale": cfg.timescale, "retention_days": cfg.messages_retention_days}
    if args.command == "migrate":
        migrate.upgrade(cfg.database_url, args.revision, **opts)
    else:
        migrate.downgrade(cfg.database_url, args.revision, **opts)
    print(json.dumps({"service": "backend", "msg": f"{args.command} to {args.revision}: done"}))
    return 0


def cmd_openapi(args: argparse.Namespace) -> int:
    text = json.dumps(openapi_document(), indent=2, sort_keys=True) + "\n"
    if args.out == "-":
        sys.stdout.write(text)
    else:
        Path(args.out).write_text(text, encoding="utf-8")
    return 0


def _read_password() -> str:
    env = os.environ.get("SENTINEL_NEW_PASSWORD")
    if env:
        return env
    if sys.stdin.isatty():
        first = getpass.getpass("Password: ")
        if first != getpass.getpass("Repeat: "):
            raise ConfigError("passwords do not match")
        return first
    return sys.stdin.readline().rstrip("\n")


async def _create_user(cfg: BackendConfig, email: str, role: str, password: str) -> str:
    from pydantic import ValidationError
    from sqlalchemy.exc import IntegrityError

    from app import audit
    from app.api.schemas import UserCreate
    from app.db.models import User
    from app.db.session import make_engine, make_sessionmaker
    from app.security import hash_password

    try:
        body = UserCreate(email=email, password=password, role=role)  # type: ignore[arg-type]
    except ValidationError as exc:
        raise ConfigError(
            "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        ) from exc
    engine = make_engine(cfg.database_url, pool_size=1)
    try:
        async with make_sessionmaker(engine)() as db:
            user = User(
                email=body.email, password_hash=hash_password(body.password), role=body.role
            )
            db.add(user)
            try:
                await db.flush()
            except IntegrityError as exc:
                raise ConfigError(f"{body.email} is already registered") from exc
            await audit.record(
                db,
                actor="cli",
                action="user.create",
                target_type="user",
                target_id=user.id,
                data={"email": user.email, "role": user.role},
            )
            await db.commit()
            return str(user.id)
    finally:
        await engine.dispose()


async def bootstrap_admin(cfg: BackendConfig, env: Mapping[str, str]) -> str | None:
    """First start: create ``BOOTSTRAP_ADMIN_EMAIL`` as admin if there is no admin yet.

    Skipped (with a log line) when unset, when an admin exists, or when the password is still a
    placeholder. Returns the new user's ID, or None.
    """
    from sqlalchemy import select

    from app.db.models import User
    from app.db.session import make_engine, make_sessionmaker

    email = env.get("BOOTSTRAP_ADMIN_EMAIL", "").strip()
    password = env.get("BOOTSTRAP_ADMIN_PASSWORD", "")
    if not email:
        return None
    engine = make_engine(cfg.database_url, pool_size=1)
    try:
        async with make_sessionmaker(engine)() as db:
            existing = await db.execute(select(User.id).where(User.role == "admin").limit(1))
            if existing.first() is not None:
                return None
    finally:
        await engine.dispose()
    if password in PLACEHOLDER_SECRETS:
        log.warning("no admin yet and BOOTSTRAP_ADMIN_PASSWORD is a placeholder; not creating one")
        return None
    user_id = await _create_user(cfg, email, "admin", password)
    log.info("bootstrap admin created", extra={"user_id": user_id})
    return user_id


def cmd_create_user(args: argparse.Namespace) -> int:
    cfg = _config()
    user_id = asyncio.run(_create_user(cfg, args.email, args.role, _read_password()))
    print(json.dumps({"service": "backend", "msg": "user created", "user_id": user_id}))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m app", description="DroneNet Sentinel backend")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command")
    serve = sub.add_parser("serve", help="run the API (default)")
    serve.add_argument("--migrate", action="store_true", help="upgrade the database first")
    serve.set_defaults(func=cmd_serve)
    up = sub.add_parser("migrate", help="upgrade the database schema")
    up.add_argument("--revision", default="head")
    up.set_defaults(func=cmd_migrate)
    down = sub.add_parser("downgrade", help="downgrade the database schema")
    down.add_argument("--revision", default="base")
    down.set_defaults(func=cmd_migrate)
    oa = sub.add_parser("openapi", help="write the OpenAPI document")
    oa.add_argument("--out", default="-", help="file path, or - for stdout")
    oa.set_defaults(func=cmd_openapi)
    cu = sub.add_parser("create-user", help="create a user (password from env or stdin)")
    cu.add_argument("--email", required=True)
    cu.add_argument("--role", choices=["admin", "analyst"], required=True)
    cu.set_defaults(func=cmd_create_user)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command is None:
        args = build_parser().parse_args(["serve", *(argv or [])])
    try:
        return int(args.func(args))
    except ConfigError as exc:
        print(
            json.dumps({"service": "backend", "level": "error", "msg": str(exc)}), file=sys.stderr
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
