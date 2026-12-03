# Attacks — local attack simulator

**Status:** skeleton (Phase 1). Implemented in Phase 3b — see `PROMPTS.md`.

## Purpose
Runs predefined attack scenarios (`scenarios/*.yaml`) against the **local PX4 SITL simulation only**:
command injection, replay, flooding, spoofed sys_id, GPS/param/mission/telemetry tampering. Every run writes
`start`/`end` labels to Redis stream `mav:labels` (the `end` label is written in a `finally`, also on Ctrl-C).

Safety (enforced in code, with tests, in Phase 3b): targets are resolved and refused unless they are in
127.0.0.0/8, ::1 or the compose subnet; packet rate and duration are capped; no RF/hardware attacks, ever.

## Run
```bash
# from the repo root, once:
make setup                      # .venv with every Python service + dronenet_common (editable)
.venv/bin/python -m attacks

# container (build context is the repo root):
docker build -f attacks/Dockerfile -t dronenet/attacks .
```

## Test and lint
```bash
make -C attacks test PYTHON=$PWD/.venv/bin/python
make -C attacks lint PYTHON=$PWD/.venv/bin/python
```
Tests never need PX4, Docker or the network: they use `fixtures/` and mocks. Live tests are opt-in (`-m live`).

## Dependencies
`dronenet_common` (from `../common`) is installed next to this package, not declared as a pip
dependency, so pip can never resolve it from PyPI (dependency-confusion guard, ADR-0001).
Runtime dependencies arrive in Phase 3b: pymavlink, redis, pyyaml.
