# DroneNet Sentinel — Progress

Source of truth for what is done, what is next, and known issues. Update at the end of every session.

## Current status
- **Current phase:** Phase 2 — Requirements (done on branch `phase-2-requirements`, based on `phase-1-scaffold`)
- **Last updated:** 2026-12-03

## Phase checklist
| Phase | Name | Status |
|---|---|---|
| 0 | Environment check | ⚠️ Partial — cloud container checked; PX4 SITL + Docker must be verified on the developer machine |
| 1 | Workspace setup | ✅ Implemented — `docker compose up` health + first CI run still to verify |
| 2 | Requirements | ✅ `docs/requirements.md` — 65 FR, 34 NFR, 17 metrics, all traced |
| 3a | Sensor (MAVLink proxy) | ☐ |
| 3b | Attack simulator | ☐ |
| 3c | Dataset and ML | ☐ |
| 4 | Backend and tools | ☐ |
| 5 | Sentinel agent | ☐ |
| 6 | Settings and guardrails | ☐ |
| 7 | Testing | ☐ |
| 8a | 3D website foundation | ☐ |
| 8b | Live 3D airspace | ☐ |
| 8c | Graph, alerts, agent panel, replay | ☐ |
| 8d | Drone Anatomy & Attack Surface | ☐ (spec in `docs/drone-anatomy.md`, mock preview exists) |
| 9 | Improve | ☐ |
| 10 | Demo and report | ☐ |
| 11 | Stretch (optional) | ☐ |

Docs already present: `CLAUDE.md`, `PROMPTS.md`, `docs/drone-anatomy.md`, `docs/adr/0002-extend-attack-types.md`.

## Phase 0 — Environment check results (cloud container, Ubuntu 24.04, 2026-12-03)
| Item | Required | Found | Status |
|---|---|---|---|
| Python | 3.11 | 3.11.18 (`python3.11`; default `python3` is 3.13) | ✅ |
| uv | optional | 0.11.32 | ✅ |
| Node | 20 LTS | 22.23.5 | ⚠️ works; pin 20 via `.nvmrc`, CI uses 20 |
| npm | any | 10.9.9 | ✅ |
| git | any | 2.43.0 | ✅ |
| make | any | GNU Make 4.3 | ✅ |
| Docker CLI + compose | yes | Docker 29.9.3, Compose v5.7.1 | ✅ CLI only |
| Docker daemon | yes | not running in the cloud container | ❌ here — `docker compose config` works, `up` does not |
| pymavlink | yes | installs and imports on 3.11 | ✅ |
| PX4-Autopilot / Gazebo | yes | not installed (cloud container) | ❌ here — must run on developer machine |
| SITL HEARTBEAT on UDP 14540 | yes | not testable without PX4 | ❌ here |

### To finish Phase 0 on your own machine (Ubuntu 22.04/24.04)
```bash
# Docker
curl -fsSL https://get.docker.com | sh && sudo usermod -aG docker $USER   # log out/in afterwards
docker compose version

# PX4 SITL (headless is enough for development)
git clone https://github.com/PX4/PX4-Autopilot.git --recursive
bash ./PX4-Autopilot/Tools/setup/ubuntu.sh        # reboot afterwards
cd PX4-Autopilot && make px4_sitl gz_x500         # or: make px4_sitl none_iris  (headless, lighter)

# Heartbeat check (separate terminal)
python3.11 -m venv .venv && . .venv/bin/activate && pip install pymavlink
python - <<'EOF'
from pymavlink import mavutil
m = mavutil.mavlink_connection("udpin:0.0.0.0:14540")
hb = m.wait_heartbeat(timeout=30)
print("HEARTBEAT OK" if hb else "NO HEARTBEAT", "sys", m.target_system, "comp", m.target_component)
EOF
```
Phase 0 acceptance (heartbeat received) is **not yet met** — tick it here once the script prints `HEARTBEAT OK`.

## Known issues / constraints
- Cloud sessions have no Docker daemon, no PX4, no Anthropic API key, no Ollama: compose/SITL/live-LLM steps are
  written and validated (`docker compose config`, unit tests with fixtures) here, and run for real on the developer machine.

## Phase 1 — Workspace setup (2026-12-03, branch `phase-1-scaffold`)
Built: monorepo layout; `docker-compose.yml` (Postgres 16 + TimescaleDB + pgvector, Redis 7, MinIO + bucket init,
MLflow, optional Ollama profile; healthchecks + named volumes + fixed subnet 172.28.0.0/16); root `Makefile`;
`.env.example`; `.python-version`, `.nvmrc`, `.gitignore`, `.editorconfig`, `ruff.toml`; pre-commit; GitHub Actions CI;
READMEs; ADR-0001. `contracts/`: 8 JSON Schemas + examples. `common/` (`dronenet_common`): Pydantic models,
schema validator, stream names/caps/encoding. Skeletons with Dockerfile, Makefile, README and placeholder tests:
sensor, attacks, ml, backend (`app/` + `agent/`), web (Next.js 16 config, vitest, one tested config module).

| Acceptance criterion | Result |
|---|---|
| `make lint` passes | ✅ all 6 services (ruff, black, eslint, prettier, tsc) |
| `make test` passes, contract tests real | ✅ common 95 tests (99% coverage), 3 placeholder tests per Python service, 3 web tests |
| pre-commit hooks pass on all files | ✅ |
| `docker compose config` validates | ✅ (`make config`); fails with a clear message when `.env` is missing |
| `docker compose up -d` → all healthy | ⏳ not runnable in the cloud container (no Docker daemon) — run `make up` on your machine |
| CI green on first push | ⏳ no remote repository connected yet |
| Dockerfile installs | ⚠️ simulated only (non-editable `pip install ./common ./sensor` + `DRONENET_CONTRACTS_DIR`); real `docker build` on your machine |

Decisions (ADR-0001): stream entries are `{"data": "<json>"}`; WS `messages` items are `{"id", "msg"}`;
models are strict for numbers/booleans; services don't declare `dronenet-common` as a pip dependency
(dependency-confusion guard). Web: vitest 4 (vitest 5 needs Node ≥ 22), Vite pinned to 7 via `overrides`,
TypeScript 5.9 and ESLint 9 (eslint-config-next compatibility).

## Phase 2 — Requirements (2026-12-03, branch `phase-2-requirements`)
Owner decisions: **3 simulated drones**; **balanced** targets (macro-F1 ≥ 0.90, safety-critical recall ≥ 0.95,
≤ 1 false alarm/h, p95 latency < 500 ms); **MoSCoW** priorities; full system **local**, plus an optional public
**mock-data** UI for the examiner.

`docs/requirements.md`: problem, objectives, scope/out-of-scope, roles, 9 classes with detection signals,
FR-1…FR-65 and NFR-1…NFR-34 (each with priority), 15 user stories with acceptance criteria, 17 success metrics
with numeric targets, STRIDE threat model of Sentinel itself (14 threats), assumptions, 10 risks, traceability
matrix (every FR/NFR → owner phase → planned test → story/metric), glossary.

| Acceptance criterion | Result |
|---|---|
| every FR/NFR has an ID, an owner phase and a planned test | ✅ checked automatically by `scripts/check_requirements.py` (`make check-docs`, CI job `docs`) |
| metrics have numeric targets | ✅ (same checker) |

Also changed: `docker-compose.yml` now publishes every port on 127.0.0.1 only (NFR-17 — Phase 1 exposed them on all
interfaces). Open item: design load assumes ≤ 250 msg/s per drone (A5) — measure in Phase 3a and update §7.

## Next
1. On your machine: `cp .env.example .env` (set CHANGE_ME values) → `make setup` → `make up` → all services healthy.
2. Finish Phase 0: PX4 SITL heartbeat check (commands above).
3. Push `phase-1-scaffold` to GitHub, check CI is green, open the Phase 1 PR.
4. Review `docs/requirements.md` (especially the targets in §9 and the Won't list in §3.2), then Phase 3a — Sensor.
