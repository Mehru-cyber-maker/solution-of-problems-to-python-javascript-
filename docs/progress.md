# DroneNet Sentinel — Progress

Source of truth for what is done, what is next, and known issues. Update at the end of every session.

## Current status
- **Current phase:** Phase 1 — Workspace setup (plan proposed, awaiting approval)
- **Last updated:** 2026-12-03

## Phase checklist
| Phase | Name | Status |
|---|---|---|
| 0 | Environment check | ⚠️ Partial — cloud container checked; PX4 SITL + Docker must be verified on the developer machine |
| 1 | Workspace setup | ⏳ Plan proposed |
| 2 | Requirements | ☐ |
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

## Next
- Approve the Phase 1 plan, then scaffold the monorepo on branch `phase-1-scaffold`.
