# Backend — FastAPI API and the Sentinel agent

**Status:** skeleton (Phase 1). Implemented in Phase 4 (API) and 5 (agent) — see `PROMPTS.md`.

## Purpose
`app/` — FastAPI REST + WebSocket `/ws/live`, JWT auth (roles `admin`, `analyst`), PostgreSQL +
TimescaleDB + pgvector, MinIO pre-signed URLs, approvals (the only writer of `mav:control`), audit log.

`agent/` — the LangGraph agent "Sentinel": alert-triggered investigation loop and chat copilot. Every
state-changing action needs admin approval; answers cite evidence; `agent/evals/` holds the eval set.

## Run
```bash
# from the repo root, once:
make setup                      # .venv with every Python service + dronenet_common (editable)
.venv/bin/python -m app

# container (build context is the repo root):
docker build -f backend/Dockerfile -t dronenet/backend .
```

## Test and lint
```bash
make -C backend test PYTHON=$PWD/.venv/bin/python
make -C backend lint PYTHON=$PWD/.venv/bin/python
```
Tests never need PX4, Docker or the network: they use `fixtures/` and mocks. Live tests are opt-in (`-m live`).

## Dependencies
`dronenet_common` (from `../common`) is installed next to this package, not declared as a pip
dependency, so pip can never resolve it from PyPI (dependency-confusion guard, ADR-0001).
Runtime dependencies arrive in Phase 4 (API) and 5 (agent): fastapi, uvicorn, sqlalchemy, alembic, asyncpg, redis, langgraph, anthropic, argon2-cffi.
