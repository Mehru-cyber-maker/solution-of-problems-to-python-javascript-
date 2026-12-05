# Attacks — local attack simulator

**Status:** implemented (Phase 3b).

## Purpose
Runs predefined attack scenarios (`scenarios/*.yaml`) against the **local PX4 SITL simulation only** and
produces labelled traffic for the detector: command injection, replay, flooding, spoofed sys_id, and
GPS / param / mission / telemetry tampering. Every run writes a `start`/`end` label pair to Redis stream
`mav:labels` (the `end` label is written in a `finally`, so it is emitted on a clean finish, a crash **and**
Ctrl-C), which the Phase 3c dataset builder uses to bound each attack interval.

Packets are injected **through the sensor's proxy ports** (not straight at the drone or GCS), so the traffic
flows through the inline proxy exactly as it will in the live demo and appears on `mav:messages`.

## Safety (enforced in code, with tests)
- **Local targets only** (`attacks/guard.py`, FR-11 / NFR-21): the target host is resolved to every IP it
  maps to, and the run is refused before a socket is opened unless *all* of them fall inside `127.0.0.0/8`,
  `::1` or the compose subnet `172.28.0.0/16`. A hostname that resolves to both a loopback and a public
  address (DNS rebinding) is refused, and the sender is pinned to the checked IP address, so the name is
  never resolved again (a DNS answer that changes after the check cannot redirect a packet). The only
  widening is `ATTACK_ALLOWED_CIDR`, which must be loopback or a Docker bridge network: a /16 or smaller
  inside `172.16.0.0/12`, or a /20 or smaller inside `192.168.0.0/16`. LAN ranges (`10.0.0.0/8`, all of
  `192.168.0.0/16`) are refused, because a real drone or GCS can live there.
- **Hard caps** (`attacks/config.py`, FR-12): `ATTACK_MAX_RATE_HZ` (default 200) and `ATTACK_MAX_DURATION_S`
  (default 120) clamp every phase regardless of what the YAML asks for.
- **Kill switch**: SIGINT/SIGTERM set a stop flag; in-flight sends stop and the `end` label is still written.
- **MAVLink-level only**: no RF, hardware or firmware attacks — ever. Those stay documentation-only.

## Usage
```bash
# from the repo root, once:
make setup                       # .venv with every Python service + dronenet_common (editable)

# run one scenario against local SITL (writes labels to mav:labels):
.venv/bin/python -m attacks run scenarios/command_injection.yaml

# see exactly what a scenario would send, without sending or touching Redis:
.venv/bin/python -m attacks run scenarios/replay.yaml --dry-run

# build the full dataset matrix (8 attack types x 3 param sets x N seeds) and run it:
.venv/bin/python -m attacks dataset --seeds 1,2,3
.venv/bin/python -m attacks dataset --seeds 1,2,3 --dry-run   # preview + print the matrix hash

# container (build context is the repo root):
docker build -f attacks/Dockerfile -t dronenet/attacks .
```
A non-local target exits with code 2 and a message naming the offending address.

### Normal prelude: real SITL vs. synthetic (`--prelude`)
A scenario's `normal_prelude_s` is the benign flight before the first attack phase. How it is produced depends
on what is running, so it is a run option, not part of the scenario file:

| Mode | When | What the runner does |
|---|---|---|
| `live` | real PX4 SITL + a GCS are running | sends nothing and waits `normal_prelude_s`; the real traffic through the proxy is the normal flight |
| `synthetic` | no real endpoints (fake SITL, tests) | generates PX4-like telemetry and GCS traffic **from the real endpoints' ports** (`14580+i`, `14550`) |
| `auto` (default) | — | `live` if any of those ports is already bound on the target host, else `synthetic` (logged) |

Real PX4 and QGroundControl hold `14580+i` and `14550`, so a synthetic prelude cannot run beside them (and
must not: it would impersonate them). `--prelude synthetic` with those ports held exits with code 2 before
anything is sent; `auto` switches to `live` instead. The chosen mode is reported as `prelude_mode` in the run
stats and the `dataset` manifest. Ctrl-C during a live prelude stops within 0.25 s; no label is written
because no attack phase started.

## Configuration (environment)
| Variable | Default | Meaning |
|---|---|---|
| `ATTACK_TARGET_HOST` | `127.0.0.1` | target host (must resolve inside the allowed networks) |
| `ATTACK_MAX_RATE_HZ` | `200` | hard per-phase packet-rate cap |
| `ATTACK_PRELUDE_MODE` | `auto` | normal prelude: `auto`, `live` or `synthetic` (overridden by `--prelude`) |
| `ATTACK_MAX_DURATION_S` | `120` | hard per-phase duration cap |
| `ATTACK_ALLOWED_CIDR` | — | comma-separated extra ranges to allow: loopback or Docker bridge networks only (see Safety) |
| `SENSOR_DRONES` | `3` | number of simulated drones |
| `SENSOR_LISTEN_BASE_PORT` | `14540` | proxy drone side (inject **as a drone** to reach the GCS) |
| `SENSOR_GCS_SIDE_BASE_PORT` | `14560` | proxy GCS side (inject **as the GCS** to reach drone `i`) |
| `REDIS_URL` | `redis://localhost:6379/0` | where labels are written; against the compose Redis connect as the `attacks` ACL user (may only XADD `mav:labels`): `redis://attacks:<REDIS_ATTACKS_PASSWORD>@…` (NFR-18) |

Drone `i` (0-based) has `sys_id = i + 1`; see ADR-0003 for the full port map.

## Scenario file format
See [`scenarios/README.md`](../scenarios/README.md). A scenario is validated by a Pydantic schema
(`attacks/scenarios.py`): a `scenario_id`, a `seed`, an optional `normal_prelude_s`, and one or more
`phases`, each with an `attack_type`, `duration_s`, `target_sys_id`, an `attacker` endpoint, and optional
`role`, `rate_hz` and type-specific `params`.

## Test and lint
```bash
make -C attacks test PYTHON=$PWD/.venv/bin/python
make -C attacks lint PYTHON=$PWD/.venv/bin/python
```
Tests never need PX4, Docker or the network: they use `fakeredis`, a fake SITL UDP listener and a no-wait
clock, so the suite is deterministic and fast. Generators are pure functions and are asserted to reproduce
byte-for-byte from a seed. Live tests are opt-in (`-m live`).

## Dependencies
`dronenet_common` (from `../common`) is installed next to this package, not declared as a pip dependency, so
pip can never resolve it from PyPI (dependency-confusion guard, ADR-0001). Runtime dependencies: `pymavlink`,
`redis`, `PyYAML`.
