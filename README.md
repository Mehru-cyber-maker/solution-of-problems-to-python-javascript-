# DroneNet Sentinel

> Sentinel sits inline between simulated drones and their ground station, detects MAVLink attacks in under
> 500 ms, has an AI analyst explain each one with cited evidence, and blocks the attacker only after a human approves.

Final-year project: an agentic AI platform for drone-to-ground-station (MAVLink over UDP) security, 100% software
(drones are simulated with PX4 SITL).

**Status:** Phase 1 (monorepo scaffold + data contracts). Progress: [`docs/progress.md`](docs/progress.md) ·
Plan: [`PROMPTS.md`](PROMPTS.md) · Project guide: [`CLAUDE.md`](CLAUDE.md)

## Architecture

```mermaid
flowchart LR
  PX4[PX4 SITL drones] -- UDP 14540 --> S[sensor<br/>inline MAVLink proxy]
  S -- UDP 14550 --> GCS[Ground station<br/>QGroundControl]
  ATK[attacks<br/>local simulator] -- UDP --> S
  ATK -- mav:labels --> ML
  S -- mav:messages --> ML[ml inference<br/>rules + XGBoost + SHAP]
  S -- PCAPs --> MINIO[(MinIO)]
  ML -- mav:alerts --> AG[backend agent<br/>Sentinel / LangGraph]
  AG -- agent:steps --> BE[backend<br/>FastAPI]
  S -- mav:messages --> BE
  BE <--> PG[(Postgres<br/>TimescaleDB + pgvector)]
  BE -- WS /ws/live --> WEB[web<br/>Next.js + 3D]
  BE -- "mav:control<br/>(admin-approved blocks)" --> S
```

```
PX4 SITL ──UDP──► sensor (proxy) ──UDP──► GCS
                    │  ▲ mav:control (approved blocks)
                    ▼  │
              mav:messages ──► ml inference ──► mav:alerts ──► backend agent ──► agent:steps
                    │                                               │
                    └──────────────► backend (TimescaleDB, WS /ws/live) ◄────┘ ──► web
attacks/ ──UDP──► sensor (proxy)   and   attacks/ ──► mav:labels ──► ml dataset builder
```

Why a proxy and not a sniffer: a sniffer can detect but cannot **block**. Inline, an approved `block_sender`
really drops the attacker's packets, and the proxy fails **open** if Redis is down so monitoring never grounds a drone.

## Repository

| Folder | What | Phase |
|---|---|---|
| [`contracts/`](contracts/) | JSON Schemas — source of truth for every data shape | 1 ✅ |
| [`common/`](common/) | `dronenet_common`: Pydantic models, schema validation, stream helpers, features, the component catalogue (`components.yaml`) and physics checks | 1 ✅ (features 3a/3c) |
| [`sensor/`](sensor/) | inline MAVLink UDP proxy, PCAPs, block enforcement | 3a |
| [`attacks/`](attacks/) | local-only attack simulator + labels | 3b |
| [`ml/`](ml/) | dataset, training, evaluation, inference | 3c |
| [`backend/`](backend/) | FastAPI API (`app/`) and the Sentinel agent (`agent/`) | 4, 5, 6 |
| [`web/`](web/) | Next.js 3D dashboard (runs on mock data) | 8a–8d |
| `fixtures/` `scenarios/` `scripts/` `docs/` | test recordings, attack scenarios, tooling, documentation | — |

## Quick start

Prerequisites: Python 3.11, Node 20, Docker with compose, make. PX4 SITL for live traffic (see `docs/progress.md`).

```bash
cp .env.example .env        # set every CHANGE_ME value
make setup                  # .venv (Python 3.11) with all services + web node_modules
make lint && make test      # everything
make up                     # Postgres+TimescaleDB+pgvector, Redis, MinIO, MLflow
make config                 # validate docker-compose.yml without starting it
```

| Service | Port |
|---|---|
| PX4 SITL → sensor | UDP 14540 / 14580 |
| sensor → GCS | UDP 14550 |
| Redis | 6379 |
| PostgreSQL | 5432 |
| MinIO API / console | 9000 / 9001 |
| MLflow | 5000 |
| Backend | 8000 |
| Web | 3000 |
| Ollama (optional, `--profile ollama`) | 11434 |

## Development rules (short version — details in `CLAUDE.md`)
- One phase per branch (`phase-<n>-<name>`), conventional commits, plan before code, tests and lint before commit.
- Attacks only ever target localhost / SITL / the compose network; RF and hardware threats are documentation only.
- The agent never blocks on its own: `block_sender` creates a pending approval that an admin must accept.
- Install pre-commit hooks once: `.venv/bin/pip install pre-commit && .venv/bin/pre-commit install`.
