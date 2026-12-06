#!/usr/bin/env python3
"""Write ``.env`` from ``.env.example`` with fresh random secrets (no CHANGE_ME left).

For a demo or development machine: every password and the JWT secret are random, the database URLs
match the generated Postgres password, the web origin is http://127.0.0.1:3000 (the address
``make -C web demo-web`` serves), and the agent uses the offline reference analyst unless an
Anthropic API key is given.

    python3 scripts/make_env.py                    # writes .env; refuses to overwrite one
    python3 scripts/make_env.py --force            # replaces .env (the old one is kept as .env.bak)
    ANTHROPIC_API_KEY=... python3 scripts/make_env.py   # use the Anthropic API for the agent

The admin sign-in (BOOTSTRAP_ADMIN_EMAIL / BOOTSTRAP_ADMIN_PASSWORD) is printed once at the end;
it is also in .env. The file is created with mode 0600. Standard library only.
"""

from __future__ import annotations

import argparse
import os
import re
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LINE = re.compile(r"^([A-Z][A-Z0-9_]*)=(.*)$")
REDIS_USERS = ("ADMIN", "SENSOR", "ML", "BACKEND", "ATTACKS")
WEB_ORIGIN = "http://127.0.0.1:3000"


def generate(template: str, api_key: str = "") -> tuple[str, dict[str, str]]:
    """Returns the new file's text and the values that were set."""
    pg_password = secrets.token_hex(24)
    keys = {m.group(1): m.group(2) for m in map(LINE.match, template.splitlines()) if m}
    user = keys.get("POSTGRES_USER", "sentinel")
    db = keys.get("POSTGRES_DB", "sentinel")
    port = keys.get("POSTGRES_PORT", "5432")
    values = {
        "APP_ENV": "demo",
        "POSTGRES_PASSWORD": pg_password,
        "DATABASE_URL": f"postgresql+asyncpg://{user}:{pg_password}@localhost:{port}/{db}",
        "MINIO_ROOT_PASSWORD": secrets.token_hex(24),
        "JWT_SECRET": secrets.token_urlsafe(48),
        "BOOTSTRAP_ADMIN_PASSWORD": secrets.token_urlsafe(15),
        "CORS_ORIGIN": WEB_ORIGIN,
        # `make demo` (local stack) creates a throw-away database on the compose Postgres; the
        # image's POSTGRES_USER is a superuser, so it can create databases and extensions.
        "E2E_DATABASE_URL": f"postgresql+asyncpg://{user}:{pg_password}@127.0.0.1:{port}/{db}",
    }
    for name in REDIS_USERS:
        values[f"REDIS_{name}_PASSWORD"] = secrets.token_hex(24)
    if api_key:
        values |= {
            "LLM_PROVIDER": "anthropic",
            "LLM_FALLBACK": "reference",
            "ANTHROPIC_API_KEY": api_key,
        }
    else:
        # No key: the offline reference analyst (ADR-0010), so investigations still end in a
        # block request instead of the no-LLM fallback's `monitor`.
        values |= {"LLM_PROVIDER": "reference", "LLM_FALLBACK": "none"}

    out, seen = [], set()
    for line in template.splitlines():
        m = LINE.match(line)
        if m and m.group(1) in values:
            out.append(f"{m.group(1)}={values[m.group(1)]}")
            seen.add(m.group(1))
        else:
            out.append(line)
    missing = sorted(set(values) - seen)
    if missing:
        raise SystemExit(f"make_env: .env.example has no line for {', '.join(missing)}")
    text = "\n".join(out) + "\n"
    left = [m.group(1) for m in map(LINE.match, out) if m and "CHANGE_ME" in m.group(2)]
    if left:
        raise SystemExit(f"make_env: placeholders left for {', '.join(left)}")
    return text, values


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument(
        "--force", action="store_true", help="replace an existing .env (kept as .env.bak)"
    )
    p.add_argument("--out", type=Path, default=ROOT / ".env")
    p.add_argument("--template", type=Path, default=ROOT / ".env.example")
    p.add_argument("--quiet", action="store_true", help="do not print the admin sign-in")
    args = p.parse_args(argv)

    if args.out.exists() and not args.force:
        print(f"make_env: {args.out} exists; keeping it (use --force to replace it)")
        return 0
    text, values = generate(args.template.read_text(), os.environ.get("ANTHROPIC_API_KEY", ""))
    if args.out.exists():
        args.out.replace(args.out.with_name(args.out.name + ".bak"))
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", newline="\n") as f:
        f.write(text)
    print(f"make_env: wrote {args.out} (agent: {values['LLM_PROVIDER']})")
    if not args.quiet:
        env = {m.group(1): m.group(2) for m in map(LINE.match, text.splitlines()) if m}
        email = env.get("BOOTSTRAP_ADMIN_EMAIL", "")
        print(
            f"admin sign-in for the compose stack: {email} / {values['BOOTSTRAP_ADMIN_PASSWORD']}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
