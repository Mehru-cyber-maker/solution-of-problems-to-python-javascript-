#!/usr/bin/env bash
# The scripted 3-minute demo (Phase 10): normal flight -> injection attack -> alert -> agent
# explanation -> human approval -> block -> traffic stops. See docs/demo-fallback.md.
#
#   scripts/demo.sh                    local stack (Redis, sensor, ML, backend as local processes),
#                                      the presenter approves in the web UI or presses Enter
#   scripts/demo.sh --auto             approves by itself (rehearsal, CI smoke test)
#   scripts/demo.sh --pace 8           pause 8 s after each step to narrate it
#   scripts/demo.sh --stack compose    docker compose + PX4 SITL (start both first, docs/demo.md)
#   ... --stack compose --simulate-peers   docker compose, the harness plays the drones and the GCS
#   scripts/demo.sh --reset            clean up after an interrupted demo, so it can run again
#
# The local stack needs PostgreSQL (E2E_DATABASE_URL or TEST_DATABASE_URL, as for make e2e) and a
# model bundle (models/current, or E2E_MODEL_DIR). Every packet goes to 127.0.0.1 only.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PYTHON:-$ROOT/.venv/bin/python}"
command -v "$PYTHON" >/dev/null 2>&1 || PYTHON=python3

stack="${E2E_TARGET:-local}"
reset=0
for arg in "$@"; do
  case "$arg" in
    --stack=*) stack="${arg#--stack=}" ;;
    --reset) reset=1 ;;
  esac
done
prev=""
for arg in "$@"; do
  [ "$prev" = "--stack" ] && stack="$arg"
  prev="$arg"
done

# The database URL can come from .env (scripts/make_env.py writes one for the compose Postgres).
if [ -z "${E2E_DATABASE_URL:-}${TEST_DATABASE_URL:-}" ] && [ -f "$ROOT/.env" ]; then
  url="$(sed -n 's/^E2E_DATABASE_URL=//p' "$ROOT/.env" | tail -n 1)"
  if [ -n "$url" ]; then export E2E_DATABASE_URL="$url"; fi
fi

if [ "$stack" = "local" ] && [ "$reset" = 0 ]; then
  if [ -z "${E2E_DATABASE_URL:-}${TEST_DATABASE_URL:-}" ]; then
    echo "demo: set E2E_DATABASE_URL (or TEST_DATABASE_URL) to a PostgreSQL server, e.g." >&2
    echo "      postgresql+asyncpg://postgres@127.0.0.1:5432/postgres (a throw-away database is created)" >&2
    exit 2
  fi
  model="${E2E_MODEL_DIR:-$ROOT/models/current}"
  if [ ! -f "$model/metadata.json" ]; then
    echo "demo: no model bundle in $model: train one (make -C ml data dataset train) or set E2E_MODEL_DIR" >&2
    exit 2
  fi
fi

cd "$ROOT/e2e"
exec "$PYTHON" -m e2e.demo "$@"
