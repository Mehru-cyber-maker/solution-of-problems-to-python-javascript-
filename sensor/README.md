# Sensor — inline MAVLink UDP proxy

**Status:** skeleton (Phase 1). Implemented in Phase 3a — see `PROMPTS.md`.

## Purpose
Sits inline between PX4 SITL and the ground station (UDP 14540 in → UDP 14550 out). Decodes every
MAVLink frame with pymavlink, publishes it to Redis stream `mav:messages`, records rolling PCAPs (Scapy) to
MinIO, and enforces admin-approved blocks read from `mav:control`. Adds < 5 ms latency and **fails open**
(keeps forwarding) if Redis is down, so a monitoring outage never grounds a drone.

## Run
```bash
# from the repo root, once:
make setup                      # .venv with every Python service + dronenet_common (editable)
.venv/bin/python -m sensor

# container (build context is the repo root):
docker build -f sensor/Dockerfile -t dronenet/sensor .
```

## Test and lint
```bash
make -C sensor test PYTHON=$PWD/.venv/bin/python
make -C sensor lint PYTHON=$PWD/.venv/bin/python
```
Tests never need PX4, Docker or the network: they use `fixtures/` and mocks. Live tests are opt-in (`-m live`).

## Dependencies
`dronenet_common` (from `../common`) is installed next to this package, not declared as a pip
dependency, so pip can never resolve it from PyPI (dependency-confusion guard, ADR-0001).
Runtime dependencies arrive in Phase 3a: pymavlink, scapy, redis, minio.
