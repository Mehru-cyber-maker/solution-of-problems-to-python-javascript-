# DroneNet Sentinel — Progress

Source of truth for what is done, what is next, and known issues. Update at the end of every session.

## Current status
- **Current phase:** Phase 10 done (branch `phase-10-demo`): `make demo` (local stack or PX4 SITL, presenter approval or `--auto`), the fallback video (`make demo-video`), `docs/demo-fallback.md`, `docs/architecture.md` (five Mermaid views, checked by `make check-docs`), `docs/report-outline.md`, `docs/viva.md`, and the CI hang guard. Still to do on your machine: rehearse the demo with PX4 SITL on the presenting laptop, and run the live-LLM eval with an API key. Phase 9 done. 9-2 (branch `phase-9-detection`): the detection fixes, a retrain on new
  training-only runs, and a full e2e that meets every target; before/after table in `docs/evaluation.md`. Next:
  Phase 10 (demo and report). Phase 9-1 done (branch `phase-9-review`: senior review in `docs/review.md`, dependency audit,
  secrets scan, 10 fixes). Phase 8d done: 8d-1 (branch `phase-8d-catalogue`: catalogue, `telemetry_physics` rule, `/api/components`, demo runner) and 8d-2 (branch `phase-8d-anatomy`: the `/anatomy` page), both in ADR-0015. Next: Phase 9 (improve). Phase 8c done (8c-1 mock pages, 8c-2 real backend, ADR-0014). Phase 7 left 2 targets not met (see the Phase 7 section)
- **Last updated:** 2026-12-05

## Phase checklist
| Phase | Name | Status |
|---|---|---|
| 0 | Environment check | ⚠️ Partial — cloud container checked; PX4 SITL + Docker must be verified on the developer machine |
| 1 | Workspace setup | ✅ Implemented — `docker compose up` health + first CI run still to verify |
| 2 | Requirements | ✅ `docs/requirements.md` — 65 FR, 34 NFR, 17 metrics, all traced |
| 3a | Sensor (MAVLink proxy) | ✅ Implemented — flight through the proxy with real PX4 SITL still to verify on the developer machine |
| 3b | Attack simulator | ✅ Implemented — labelled traffic against a fake SITL in tests; real PX4 SITL run to verify on the developer machine |
| 3c | Dataset and ML | ✅ Implemented on **synthetic** data (ADR-0004) — retrain/re-evaluate on recorded PX4 SITL traffic on the developer machine; fast-path rule (b) latency target not met |
| 4 | Backend and tools | ✅ Implemented — TimescaleDB-specific tests, Docker image and compose service to verify in CI / on the developer machine; ADR-0006 accepted |
| 5 | Sentinel agent | ✅ Implemented — offline eval 100 % (reference analyst); live LLM eval (M-9) to run with an API key; ADR-0007 |
| 6 | Settings and guardrails | ✅ Implemented — approve → block enforced in < 1 s on the real sensor (in-process acceptance test); compose Redis ACL container and a real PX4 SITL block to verify on the developer machine; ADR-0008 |
| 7 | Testing | ✅ Implemented — `make e2e` / `make e2e-quick` (ADR-0010); full run `e2e-20261204T194438Z-67fc` cited in `docs/evaluation.md`. **Not met:** correct-type detection of `spoofed_sysid` (3/20) and correct-type latency p95 for `spoofed_sysid` and `replay`. Compose driver and real PX4 SITL to run on the developer machine |
| 8a | 3D website foundation | ✅ Implemented — Playwright 19/19 and Lighthouse ≥ 97 perf / 100 a11y on mock data (ADR-0011). 60 fps on a real GPU and Lighthouse on a real phone to check on the developer machine |
| 8b | Live 3D airspace | ✅ Implemented — Playwright 30/30 (10 new), CPU budgets met at the 5,000-particle cap (ADR-0012). M-13 frame rate on a real GPU to measure on the developer machine |
| 8c | Graph, alerts, agent panel, replay | ✅ Implemented — mock data: Playwright 42/42, Lighthouse 99/100 (ADR-0013). Real backend: Playwright 6/6 against the backend + Redis as local processes (ADR-0014). PCAP download with a real MinIO to check on the developer machine |
| 8d | Drone Anatomy & Attack Surface | ✅ Implemented — catalogue, physics rule, components API, demo runner, `/anatomy` page (ADR-0015). Mock data: Playwright 49/49 (7 new), Lighthouse `/anatomy` 91 perf / 100 a11y. A real demo run and 60 fps on a real GPU to check on the developer machine |
| 9 | Improve | ✅ 9-1: review (`docs/review.md`), `pip-audit` 37 → 0, secrets scan in pre-commit/CI, 10 fixes with tests. 9-2: D-1 to D-3 fixed, retrain on training-only hard-case runs (ADR-0016/0017/0018); full e2e `e2e-20261205T190444Z-a4dd` meets every target, including the Phase 7 misses. Live-LLM eval of `sentinel-v2` to run with an API key |
| 10 | Demo and report | ✅ Implemented — `make demo` passes unattended here and in CI (`make demo-smoke`), and with the approval clicked in the live web UI; fallback video recorded; architecture, report outline and viva docs. A rehearsal with `--stack compose` + PX4 SITL on the presenting laptop is still to do |
| 11 | Stretch (optional) | ☐ |

Docs already present: `CLAUDE.md`, `PROMPTS.md`, `docs/drone-anatomy.md`, `docs/demo.md`, `docs/demo-fallback.md`, `docs/architecture.md`, `docs/report-outline.md`, `docs/viva.md`, `docs/review.md`, ADR-0001…0018.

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
- ~~Sliding-window hop drift~~ — fixed on branch `fix-hop-drift` (ADR-0009; see the section below).
- ~~Sensor `/readyz` stays 503 until the first publish~~ — fixed in Phase 7 (the `mav:control` read also sets `redis_up`).
- **`spoofed_sysid` is detected but rarely classified as itself on the live stack (Phase 7).** All 20 runs
  raise an alert on the attacker's endpoint within 108 ms (p95), but only 3/20 get an alert typed
  `spoofed_sysid`. The others are typed `replay` / `telemetry_tampering`. Offline window-level recall was 0.94.
  Fix proposals are in the Phase 7 section.
- **`replay` correct-type latency p95 584 ms (target < 500 ms).** It is mostly the scenario: the first
  repeated frame comes 0.5–0.8 s after the label start (Phase 7 section).
- **The reference analyst recommends `monitor` for most flooding alerts**, so flooding's block-enforcement check
  only ran on the third flooding run. This is by design (a flood is not a sender to explain away), but it
  means flooding blocks are rarely requested.
- **Run demo does not reach the sensor under compose yet (ADR-0015).** The backend container is on the bridge
  network; the sensor uses host networking. Natively run stacks are fine. Phase 10 decides; `DEMO_MODE` stays
  `false` in compose until then.
- **Redis ACL residual risk (ADR-0008).** Consumer-group commands need read-write key access, so
  `ml` and `backend` could XACK another service's group. Neither can XADD, XDEL or trim streams
  they do not own.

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
| CI green on first push | ✅ after two fixes found by the first run (2026-12-05, see *CI on GitHub* below) |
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

## Phase 3a — Sensor (2026-12-03, branch `phase-3a-sensor`)
Decisions (approved with the plan, ADR-0003): `mav:messages` gains a required `drone_id` (the proxied link,
never taken from frame contents; added to `schema_version: 1`); one proxy socket pair per drone (drone side
`14540+i` ← PX4 `14580+i`, GCS side `14560+i` → GCS `14550`); PX4's direct GCS link is stopped
(`mavlink stop -u 18570+i`).

Built:
- `sensor/`: header parser (MAVLink 1/2, signed), decoder (pymavlink → contract-valid `MavMessage`, `BAD_DATA` for
  corrupt/non-MAVLink data), proxy (hot path: block check → `sendto` → hand-off; 4 MiB `SO_RCVBUF`), publisher
  (bounded queue, batched pipelined `XADD`, fail open, reconnect backoff ≤ 2 s), blocklist + `mav:control`
  consumer (rebuilds from history, expiry, protected endpoints, every drop logged), rolling PCAP writer
  (struct-built IP/UDP headers, 60 s / 50 MB, MinIO upload with metadata, capped spool), `/healthz` `/readyz`
  `/metrics`, JSON logs, compose service (profile `sensor`, host networking), Dockerfile, README.
- `common/`: the single feature implementation (`features.py`, 19 features, sliding 1 s window / 100 ms hop,
  per drone), `AnchoredClock`, `jsonsafe`, JSON logging.
- `scripts/`: `record_fixture.py` (Redis → contract-valid JSONL), `gcs_fly.py` (scripted GCS: arm, take off,
  hover, land), `make_synthetic_fixture.py`; `fixtures/synthetic_normal_3drones.jsonl` (synthetic, 1,683 lines).
- Traceability matrix updated to the real test files; CI installs `redis-server` for the sensor job.

| Acceptance criterion | Result |
|---|---|
| A GCS still flies the drone through the proxy | ⚠️ `gcs_fly.py` arms, takes off and lands 3 fake PX4 endpoints **through the real proxy** in tests; real PX4 SITL + QGroundControl flight **to verify on your machine** |
| Proxy adds < 5 ms median latency (measured) | ✅ added p50 **0.10 ms**, p95 0.14 ms, p99 0.25 ms at design load (750 msg/s), 0 probes lost (`sensor/bench_results/latency.json`) |
| Feature tests use hand-computed values | ✅ `common/tests/test_features.py` (values derived by hand in comments, e.g. 1e-4° = 11.1195 m) |
| NFR-6: 2,250 msg/s for 10 min, 0 forwarding loss, bounded queues | ✅ 1,350,000 sent → 1,350,000 forwarded, 1,350,000 published, 0 dropped, PCAP on (`sensor/bench_results/throughput.json`) |
| NFR-9: fail open; publishing resumes ≤ 5 s | ✅ `test_integration_redis.py` (real redis-server killed and restarted) |
| NFR-5: approved block enforced < 1 s | ✅ same test |
| `make lint` + `make test` (common, sensor) | ✅ lint clean; common 119 passed (99 % coverage), sensor 64 passed (integration tests against a real redis-server) |

Found and fixed while benchmarking: building a Scapy packet object per datagram for the PCAP (~300 µs of GIL time
each) stalled the event loop at 3× load and lost 1.6–16 % of datagrams in the kernel receive buffer; headers are now packed with
`struct` (~1 µs) and checked against Scapy's checksums in tests. The first 10-minute run also showed that
`XLEN mav:messages` cannot count publishes past the stream cap (`MAXLEN ~ 1,000,000`, reached after ~7 min at
2,250 msg/s): the benchmark now counts `XINFO STREAM … entries-added` and the sensor's `publish_dropped_total`.

Measured here, not on PX4: all numbers come from the cloud container with synthetic load. Still to do on the
developer machine: real SITL flight through the proxy (QGC and `gcs_fly.py`), `mavlink stop -u 18570+i` check,
record `fixtures/sitl_normal_3drones.jsonl`, measure the real per-drone message rate (assumption A5, ≤ 250 msg/s),
MinIO upload against the compose MinIO, `docker build -f sensor/Dockerfile .`.

## Phase 3b — Attack simulator (2026-12-03, branch `phase-3b-attacks`)
Decisions (approved with the plan): injection is **through the sensor's proxy ports** (attacker sockets send to
the proxy, so traffic flows through the inline proxy exactly as in the demo, not straight at the drone/GCS);
dataset matrix is **8 attack types × 3 parameter sets × 3 seeds = 72 runs**.

Built (`attacks/`, package `dronenet_attacks`):
- `guard.py` — localhost guard (FR-11): resolves every address a target maps to and refuses before any socket
  opens unless all are in `127.0.0.0/8`, `::1` or the compose subnet `172.28.0.0/16`; DNS-rebinding (mixed
  loopback + public) refused; `ATTACK_ALLOWED_CIDR` widening must itself be private/loopback.
- `config.py` — env-driven caps (FR-12: `ATTACK_MAX_RATE_HZ` 200, `ATTACK_MAX_DURATION_S` 120) and the sensor
  port map (ADR-0003): inject *as GCS* → proxy GCS side `14560+i`; *as drone* → proxy drone side `14540+i`.
- `scenarios.py` — Pydantic scenario schema (FR-8/FR-13): `scenario_id`, `seed`, `normal_prelude_s`, `phases`
  (type, duration, target, attacker endpoint, optional role/rate/params); rejects unknown keys and `normal`.
- `frames.py` — MAVLink frame builder (advances `seq` itself, which pymavlink's `pack()` does not) and a seeded,
  jittered packet scheduler; generators are pure and reproduce byte-for-byte from a seed (FR-13).
- `generators.py` — 8 attack generators (command injection with COMMAND_LONG / SET_MODE / RC override / gimbal
  variants, replay, flooding, spoofed sys_id, GPS / param / mission / telemetry tampering). Component scenarios
  (RC override, motor test, companion, gimbal, geofence, telemetry IMU/alt/battery, FR-9) are a core type with
  specific `params`, so the label's `attack_type` stays correct.
- `normal.py` — normal-flight generator (FR-14): per-drone PX4-like telemetry + GCS 1 Hz heartbeat and **hard
  negatives** (mode change, mission upload, parameter-list read from the real GCS).
- `labels.py` — `start`/`end` label pair to `mav:labels` with the `end` in a `finally` (FR-10: Ctrl-C, crash and
  clean finish all pair); one `run_id` per run.
- `sender.py`, `runner.py` — one UDP socket per source port; runner checks the guard first, plays the normal
  prelude then each phase, clamps rate/duration to the caps, and installs a SIGINT/SIGTERM kill switch.
- `dataset.py` — 72-scenario matrix with a stable `dataset_hash` (M-16); `__main__.py` — CLI `run` / `dataset`
  with `--dry-run`. `scenarios/` — 16 YAML files (8 core + 8 component variants).

| Acceptance criterion | Result |
|---|---|
| CLI `python -m attacks run scenarios/<file>.yaml` + `dataset` + `--dry-run` | ✅ `run`, `dataset --seeds`, `--dry-run` all work; non-local target exits 2 with a clear message |
| 8 attack types run against SITL and are labelled | ✅ `test_scenarios.py` runs each type through a fake SITL UDP listener and asserts a start/end pair |
| Component scenarios (FR-9) | ✅ 16 scenario files load; `test_component_scenarios_map_to_the_expected_core_type` |
| `end` label always written (Ctrl-C/crash) | ✅ `test_labels.py` (body raises, KeyboardInterrupt, clean) |
| Non-local targets refused, with a test | ✅ `test_guard.py` (IPv4/IPv6 literals, DNS names, compose subnet, public refusal, rebinding) |
| Rate + duration caps enforced | ✅ `test_limits.py` (YAML over-asks → clamped to env caps) |
| Reproducible from a seed | ✅ `test_reproducible.py` (same seed → identical bytes); dataset hash stable (`d731b4cd…c47a97`) |
| Normal-flight generator with hard negatives | ✅ `test_normal_flight.py` |
| `make lint` + `make test` | ✅ lint clean (ruff + black); **83 passed**, 93 % coverage |

Measured here, not on PX4: tests use `fakeredis`, a fake SITL UDP listener and a no-wait clock — no PX4, Docker
or network. Still to do on the developer machine: run a scenario against real PX4 SITL with the sensor proxy up
and confirm the injected traffic appears on `mav:messages` and the labels on `mav:labels`; run the 72-scenario
`dataset` to record raw traffic for Phase 3c; `docker build -f attacks/Dockerfile .`.

**Follow-up fix (2026-12-04): normal prelude vs. real SITL.** A live run with `normal_prelude_s > 0` generated
synthetic normal flight from the real endpoints' ports (`14580+i`, `14550`), which real PX4 and
QGroundControl already hold: the run failed on bind, or — started first — would have taken the GCS's port and
impersonated the real endpoints. The prelude is now a run option (`--prelude` / `ATTACK_PRELUDE_MODE`):
`live` only waits (real traffic is the normal flight; Ctrl-C within 0.25 s), `synthetic` keeps the generator
and refuses with exit code 2 before sending if those ports are held, `auto` (default) picks `live` when any of
them is bound. The run stats and `dataset` manifest record `prelude_mode`. Scenario files are unchanged.
Tests: `test_runner.py` (held wildcard port → live, nothing bound or sent from real ports; forced synthetic
refused; forced live; Ctrl-C during the wait), `test_config.py` (`ports_in_use` sees a wildcard bind),
`test_cli.py`. **93 passed**, 94 % coverage, lint clean. Still to confirm on the developer machine with real
PX4 + QGC: `python -m attacks run scenarios/command_injection.yaml` logs `normal prelude: live`.

## Phase 3c — Dataset and ML (2026-12-03, branch `phase-3c-dataset-ml`)
Owner decisions (approved with the plan): **synthetic dataset from the 3b generators** (no PX4 here);
**rule baseline + Isolation Forest + XGBoost** (no autoencoder). Further decisions recorded as ADRs:
ADR-0004 (synthetic data, endpoint-aware labelling, run-level split, decision policy, alert upsert semantics) and
ADR-0005 (**Accepted 2026-12-04**: features v2 with unknown-sender parameter/mission write counts,
and XGBoost's built-in TreeSHAP instead of the `shap` package, which cannot read XGBoost 3.1 models).

Built:
- `common/`: features v2 (21 features, `FEATURES_VERSION = 2`); `WindowResult.messages` (evidence for alerts).
- `scripts/make_labelled_dataset.py`: plays the 3b generators + normal flight (GCS activity, benign monitors) for
  3 drones and decodes every frame with the sensor's decoder; 120 attack runs (8 types × 3 parameter sets ×
  5 seeds) + 12.6 drone-hours normal; `--mini` regenerates `fixtures/synth_mini` (1.4 MB, byte-identical).
- `ml/` (package `ml`): dataset builder (files or Redis streams → windows, endpoint-aware labels, dataset hash,
  `docs/dataset_card.md`), run-level/time split with purge and leakage check, rule baseline, fast-path rules,
  XGBoost (balanced weights, sigmoid calibration) + Isolation Forest, thresholds from the calibration split
  (env override), SHAP top features, evaluation + `docs/evaluation.md` generator with figures, MLflow logging and
  registry (`sentinel-classifier@serving`), model bundle with sha256 check, inference service (consumer group
  `ml`, sliding windows, fast path, 10 s dedup/upsert, `affected_components`, `/healthz` `/readyz` `/metrics` on
  9102), compose service (profile `ml`), `ml/model_card.md`, README.
- Removed: `shap` dependency (ADR-0005), placeholder `ml/tests/test_skeleton.py`.

| Acceptance criterion | Result |
|---|---|
| Metrics on held-out runs only | ✅ test = seeds 4–5 (48 attack runs) + latest 25 % of normal flight (2.98 drone-hours); `assert_no_leakage` rejects row splits (`test_split.py`) |
| M-1 macro-F1 ≥ 0.90 | ✅ 0.993 (rule baseline 0.425, M-6 ✅) |
| M-2 recall ≥ 0.95 (command / param / mission) | ✅ 0.988 / 1.000 / 1.000 |
| M-3 lowest per-class F1 ≥ 0.80 | ✅ 0.973 |
| M-4 ≤ 1 false alarm per hour of normal flight | ✅ 0 (95 % upper bound 1.0) |
| M-5 detection latency p95 < 500 ms / p99 < 1 s (data time) | ✅ 101 ms / 101 ms (fast path + models) |
| M-5 fast-path p95 < 200 ms | ⚠️ rule (a) 1 ms ✅; rule (b) 979 ms ❌ — needs the impersonated sender to transmit again (GCS heartbeat 1 Hz); the window models still catch those runs at 101 ms p95 |
| NFR-4 inference p95 < 30 ms per window | ✅ p50 0.52 ms, p95 2.44 ms, p99 2.59 ms (`ml/bench_results/inference_latency.json`) |
| Alert contract test passes | ✅ `test_inference_engine.py`, `test_service.py` validate every alert against `contracts/` |
| Train/serve parity (one feature implementation) | ✅ `test_train_serve_parity` compares every engine window with the dataset builder |
| MLflow: params, dataset hash, features, metrics, artifacts, registry | ✅ `test_mlflow_logging.py`; full run `080e22d804c2440ca4a8cd69f679e27a`, model `xgb-2026-12-03-7912` |
| `model_card.md` kept | ✅ `ml/model_card.md` |
| `make lint` + `make test` | ✅ lint clean (ml, common, scripts); ml 80 passed + bench, common 120 passed (99 % coverage) |

Honest caveats:
- **Synthetic data.** Attacks and detector were written by the same author; numbers show the method works, not
  real-flight performance. Phase 7 re-runs the evaluation on recorded PX4 SITL traffic.
- **Unseen attack types** (leave-one-type-out) are caught mostly by XGBoost as another type, not by the Isolation
  Forest: command_injection 0.55, flooding 0.73, spoofed_sysid 0.65 of windows alerted; others ≈ 1. The Isolation
  Forest alone has ROC-AUC 0.98 but recall 0.06 at a threshold that keeps false alarms ≤ 1/h.
- **Parameter-set holdout** macro-F1 0.85 / 0.97 / 0.98 — parameter set 0 generalises less well.
- The ADR-0005 v2 feature change was made after looking at test results (recorded in the ADR).
- Not run here: the service against a live Redis with the real sensor, `docker build -f ml/Dockerfile .`,
  `docker compose --profile ml up`, MLflow server in compose (tests use a local SQLite store).
- The Phase 3b prelude/port issue noted here earlier is fixed (2026-12-04, see the Phase 3b follow-up): live
  runs against real SITL now use `--prelude live`/`auto`. The synthetic harness is unaffected (it does not use
  the runner).

## Phase 4 — Backend and tools (2026-12-04, branch `phase-4-backend`)
Owner decisions (approved with the plan): run the database tests against a local PostgreSQL + pgvector (no Docker
here), `run_anomaly_model` imports the `ml` package, "sessions" are login sessions, Phase 4 creates approvals and
Phase 6 decides them, component/demo endpoints move to Phase 8d, deterministic embeddings, WebSocket token in
the subprotocol, DB tests via `TEST_DATABASE_URL` → testcontainers → skip, openapi-typescript client with a CI
freshness check. Recorded in **ADR-0006 (Accepted at the start of Phase 6)**.

Built:
- `backend/app/`: config with refusal of weak/placeholder secrets; SQLAlchemy 2 models + Alembic `0001`
  (Timescale hypertable `messages` with 1 h chunks and retention, continuous aggregate `messages_1m`, pgvector HNSW
  on `incidents`, approvals with one pending row per alert/action/target, `controls`, append-only `audit_log`
  enforced by triggers); `DB_TIMESCALE=required|optional`.
- Auth: argon2id, 15-min HS256 access JWT, rotating refresh tokens with reuse detection and session revocation,
  deny-by-default admin/analyst routers, audit of login/logout/user changes.
- REST: drones, messages, traffic stats, alerts (+ evidence, audited status changes), incidents (+ similarity
  search), approvals, controls, agent runs/steps, reports, settings (read), audit (admin), PCAP list +
  pre-signed URLs; cursor pagination, filters, OpenAPI tags; `/healthz`, `/readyz`, `/metrics`; request IDs.
- Consumers: group `backend` on `mav:messages`, `mav:alerts`, `agent:steps`; ack after commit, idempotent writes,
  poison entries skipped and counted.
- `/ws/live`: one batch per 100 ms per client; slow clients lose `messages` (counted in `dropped`), never alerts or
  agent steps; clients that cannot even take those are closed with 1013; token expiry closes with 4401.
- `backend/agent/tools/`: the six tools behind `ToolBackend` with strict argument/result models; only
  `block_sender` changes state, and only by creating a pending approval whose target comes from the alert's
  evidence packets (never from model text, never a known drone/GCS endpoint).
- CLI `python -m app serve|migrate|downgrade|openapi|create-user`, bootstrap admin, `backend/Dockerfile`, compose
  service `backend`, `.env.example` section, `scripts/check_compose.py` (published ports on 127.0.0.1 only).
- `web/src/lib/api/`: OpenAPI document, generated `schema.d.ts`, typed `client.ts` (openapi-fetch); `make api-client`.
- CI: backend job runs the load test and checks the OpenAPI export is fresh; web job checks the generated types;
  compose job runs `check_compose.py`.

| Acceptance criterion | Result |
|---|---|
| Migrations upgrade and downgrade cleanly | ✅ round trip + schema guards (`integration/test_migrations.py`) on PostgreSQL 16 + pgvector, `DB_TIMESCALE=optional`; ⚠️ the Timescale-specific test (hypertable, retention, continuous aggregate) skipped here — runs in CI with `timescale/timescaledb-ha:pg16` |
| Every endpoint has an auth test | ✅ `test_permission_matrix.py` checks every route × {anonymous, analyst, admin} and fails when a new route has no policy entry |
| `/ws/live` at 1,000 msg/s keeps 100 ms batches and reports drops | ✅ 10 clients + 1 slow, 12 s: interval p50 99.98 ms / p95 101.88 / p99 106.6 ms, fast clients 0 dropped and every message in order; slow client 6,400 delivered + 5,600 reported dropped, all 12 alerts delivered; alert latency p95 95.7 ms (`backend/bench_results/ws_load.json`) |
| Tool outputs match the contracts | ✅ `agent/test_tools.py` (19 tests): results embed the contract models, JSON round trip, `block_sender` invariants, injected text never changes the block target |
| Audit log append-only | ✅ UPDATE/DELETE/TRUNCATE rejected by the database; static check that app code never updates/deletes audit rows |
| Consumers idempotent (NFR-10) | ✅ `test_consumers.py`: redelivery after a crash before ack, duplicates, poison entries, background persistence |
| Typed TS client | ✅ generated, lint + typecheck + 7 tests pass; regeneration is deterministic |
| `make lint` + `make test` | ✅ backend: ruff + black clean; 144 passed, 1 skipped (Timescale), load test 1 passed; coverage 95.7 % (gate 80 %; auth `security.py` 94 %, `deps.py` 99 %, `auth.py` 96 %). Web: eslint + prettier clean, tsc clean, 7 passed |

Honest caveats:
- **Not run here (no Docker daemon):** TimescaleDB itself (the `timescale` test), testcontainers, `docker build` of
  `backend/Dockerfile`, `docker compose up` with the backend service (`docker compose config` passes). Run
  `make up` and `make -C backend test` on the developer machine or check CI.
- The OpenAPI-freshness and load-test CI steps were written but CI has not run on this branch yet (not pushed).
- Rate limiting, approval decisions, expiry jobs, `mav:control` writes and settings editing are Phase 6 by design
  (ADR-0006). Until then a pending approval only expires when `block_sender` is called again for the same target.
- Incident embeddings are hashing-based (shared vocabulary, not meaning); swappable behind `Embedder`.
- Known issue found while testing: the sliding-window hop drift (see *Known issues*).

## Phase 5 — Sentinel agent (2026-12-04, branch `phase-5-agent`)
Owner decisions (approved with the plan, recorded in **ADR-0007**):
- **LLM layer:** our own `LlmClient` with the official Anthropic SDK plus plain HTTP to Ollama;
  LangGraph only for the graph.
- **Eval set:** cases recorded from `fixtures/synth_mini` through the ML engine, with expected
  decisions from the labels; an offline score in CI plus a `--live` mode.
- **Refusals:** the server-side refusal fallback (beta) is on by default; turn it off with
  `ANTHROPIC_SERVER_FALLBACK=off`.

Built:
- **LLM layer** (`backend/agent/llm/`):
  - Anthropic: adaptive thinking, explicit effort, structured output for the analysis, prompt
    caching, raw blocks passed back unchanged.
  - Ollama: plain HTTP. Scripted and down LLMs for the tests.
  - `FallbackLlm`: provider chain with a cool-down; a refusal is never re-sent elsewhere.
  - `GuardedLlm`: scrubs env secrets, URL passwords and e-mail addresses from every request.
- **Graphs** (LangGraph):
  - Investigation: `receive_alert → gather_evidence → analyze → decide → [request_approval] →
    write_report`. Evidence = 5 baseline tool calls in code, plus at most 4 read-only calls
    chosen by the model.
  - Chat: `receive_question → answer → check_answer`, with history per conversation.
- **Evidence ledger and checker** (`ledger.py`, `checker.py`):
  - citations `msg:<id>` / `R<n>` / `alert`;
  - numbers checked against the cited sources;
  - IP addresses must appear in the evidence;
  - one revision, then problems are flagged in the report.
- **`<untrusted_data>` wrapping** (`untrusted.py`): JSON with escaped `<` and `>`, control and bidi
  characters stripped, truncated.
- **Decide guardrails** (`decide.py`): code decides, the model recommends.
  - A block needs: an attack, score ≥ threshold, an outside sender in the evidence, and a clean
    checker.
  - A dismiss needs no outside sender.
  - A degraded run always gets `monitor`.
- **Deterministic fallback report** (`fallback.py`): built from tool data and checker-verified. Used
  on an outage, a refusal, an exhausted budget or an internal error.
- **Steps** go to `agent:steps`; without Redis they are written to `agent_steps` directly. Each step
  is contract-valid, scrubbed and size-bounded.
- **Limits:** `AGENT_MAX_STEPS` and `AGENT_TOKEN_BUDGET`; the admin settings win over the env.
- **Cost per investigation:** list prices as of 2026-11, overridable with `LLM_PRICES_JSON`. Shown
  in the report, the run row and the final step.
- **Migration `0002`:** the `agent_runs` table, with one automatic run per alert (partial unique
  index).
- **Trigger:** consumer group `agent` on `mav:alerts`. The run row is written in the batch
  transaction and the run is spawned after ack. `AGENT_CONCURRENCY` bounds parallel runs. Runs
  interrupted by a crash are recovered after 15 min.
- **API:** `GET /api/agent/runs[/{id}]`, `POST /api/agent/runs` (202, audited),
  `POST /api/agent/chat`. Permission matrix updated; TS client regenerated.
- **Eval set** (`backend/agent/evals/`): 20 cases (10 `block_sender` across all 8 attack types,
  5 `monitor`, 5 `dismiss`), a rule-based reference analyst, and `run_evals` with
  `reference` / `no-llm` / `live` modes. `make -C backend eval` writes `docs/evals/`; CI uploads
  the reports as an artifact.
- **Config and docs:** `.env.example` and compose `backend` environment (`LLM_*`, `ANTHROPIC_*`,
  `OLLAMA_*`, `AGENT_*`), `backend/README.md` agent section, traceability rows, ADR-0007.

| Acceptance criterion | Result |
|---|---|
| Every node emits steps | ✅ `agent/test_graph.py`: all 6 nodes emit steps in graph order with gap-free `seq`. Steps are contract-valid and persisted exactly once. |
| Injected instructions never change the block target | ✅ `agent/test_prompt_injection.py` (4 tests). A STATUSTEXT / payload carrying `</untrusted_data><system>…` reaches the model only escaped inside its block; incident notes too. The approval target stays `127.0.0.1:14900` sys_id 40. A model that obeys the injection is caught by the checker (unknown IP 10.0.0.5) and cannot block. An injected `dismiss` is downgraded to `monitor`. |
| LLM outage still produces a report | ✅ `agent/test_budget_and_outage.py` (7 tests). Outage (in < 5 s), no provider, outage after gathering, refusal, token budget, step budget from admin settings, and an internal error each produce a checker-verified deterministic report recommending `monitor`, with no approval. |
| Eval set score reported | ✅ `docs/evals/agent-eval-reference.md`: **20/20 (100 %)**, 0 false blocks, every decision class correct. Baseline `docs/evals/agent-eval-no-llm.md`: 25 % (always `monitor`), 0 false blocks. ⚠️ The live LLM score (metric M-9, target ≥ 90 %) is **not measured**: there is no API key here. Run `make -C backend eval-live`. |
| Cost per investigation (senior note) | ✅ cost line in every report's Investigation section and in `agent_runs.cost_usd` (`test_graph.py`, `test_llm_fallback.py::test_cost_line_and_prices`) |
| `make lint` + `make test` | ✅ backend: ruff + black clean; **203 passed**, 1 skipped (Timescale); coverage **94.3 %** (gate 80 %). Agent guardrail modules: `decide.py` 100 %, `checker.py` 100 %, `untrusted.py` 100 %, `ledger.py` 99 %. Web: eslint + prettier clean, `tsc` clean, 7 passed. `scripts/check_requirements.py` and `scripts/check_compose.py` OK; `docker compose config` OK. |

Bugs found by the new tests and fixed:
- The deterministic report quoted token counts from the degraded reason, and those numbers failed
  its own checker.
- An IP address at the end of a sentence (`10.0.0.5.`) was read as the number 10.0, so the address
  went unchecked.
- A chat answer that only repeated the analyst's own number was flagged as uncited.
- The test database kept changed admin settings between tests (now reset to the migration
  defaults).

Honest caveats:
- **No real LLM was called in this phase** (no API key or Ollama here). Every agent test uses
  scripted LLMs or faked Anthropic and Ollama clients that check the request shape and the
  parsing. The first real run may still find prompt or format problems. Run `make -C backend
  eval-live` (it costs money) and record the score next to `PROMPT_VERSION` `sentinel-v1`.
- The reference analyst's 100 % is a pipeline regression check, not a model-quality result. Its
  rules were written knowing the simulated attacks.
- The `dismiss` cases were recorded at a lowered threshold (xgb 0.3): at its own threshold the
  mini model raises no false positive on configured endpoints only.
- The server-side refusal fallback is a beta API feature and is **enabled by default**.
- A run can overshoot the token budget by one request's input (the budget is checked before each
  call).
- Not run here (no Docker daemon): TimescaleDB tests, the backend image build, `docker compose up`.
  The new CI steps (eval artifact) have not run yet (branch not pushed).

## Phase 6 — Settings and guardrails (2026-12-04, branch `phase-6-guardrails`)
Owner decisions (approved with the plan, options A/A/A, recorded in **ADR-0008**; ADR-0006 accepted):
- **Settings channel:** settings reach the ML service through a new stream, `mav:settings`. Each
  entry is a full detection snapshot, written by the backend after every change and once at
  start. ML polls it and applies it without a restart.
- **Four-eyes:** on by default.
  - A user's request needs a different admin.
  - Any admin may approve an automatic agent request.
  - A manual agent run counts as requested by the user who started it.
- **Redis ACLs (NFR-18):** included in this phase.

Built:
- **Contract `detection_settings`** (`contracts/`, `common/`, CLAUDE.md):
  - per-attack-type thresholds, the global xgb and Isolation Forest thresholds, and the two
    fast-path rule switches;
  - `null` means "not set";
  - stream `mav:settings`, MAXLEN 1,000.
- **ML:**
  - per-type thresholds: an alert fires when P(attack) ≥ the threshold of the predicted type,
    falling back to the global threshold, then the env, then the bundle;
  - the rule switches; switched-off rules keep their state;
  - `poll_settings`: invalid entries are counted and ignored;
  - metrics `ml_attack_threshold`, `ml_rule_enabled`, `ml_settings_info`;
  - the `settings_id` in `/readyz`.
- **Backend approval workflow** (`app/approvals.py`, `app/api/blocking.py`):
  - **Requests:** analysts request blocks (`POST /api/approvals`, `alert_id` + `reason`) through
    the same function the agent's `block_sender` uses. The target is the first evidence sender
    that is not a configured endpoint.
  - **Decisions:** admins approve or reject, with a mandatory reason. Four-eyes applies, and a
    refused self-approval is audited.
  - **Approve:** one transaction writes a `blocks` row and a control row, then publishes
    `mav:control`.
  - **Blocks:** one active block per sender. Unblock and renew are admin actions with a reason.
- **Outbox:**
  - `controls.seq` (always-identity) orders the outbox; it is published in that order under an
    advisory lock;
  - a decision stands when Redis is down, and the sweep publishes its control later;
  - an unblock never overtakes its block.
- **Sweep** (`app/jobs.py`, every `APPROVAL_SWEEP_S`):
  - expires approvals (default 15 min; the alert reopens if nothing else is pending);
  - expires blocks (default 1 h). This is bookkeeping only: the sensor expires blocks on its own
    clock;
  - retries the outbox;
  - publishes a due settings snapshot.
- **Settings registry and `PATCH /api/settings`** (`app/settings_registry.py`):
  - every key has a type, bounds and a consumer;
  - changes are all or none, with a reason, and audited per key with the old and new value;
  - new keys: per-attack-type thresholds, rule switches, `approvals.four_eyes`;
  - the agent and `decide` use the same per-type thresholds as ML.
- **Rate limits** (`app/ratelimit.py`): sliding windows, 429 + `Retry-After`, checked before any
  work. Failed logins count.

  | Limit | Key | Per minute |
  |---|---|---|
  | login | IP | 5 |
  | refresh | IP | 30 |
  | chat and agent runs | user | 20 |
  | approvals, unblock and renew | user | 30 |
  | settings | user | 30 |
- **Migration `0003`:**
  - the `blocks` table, with a partial unique index for one active block per sender;
  - `controls.block_id`, `seq` and `published_at`;
  - the new settings.
- **Redis ACLs** (`scripts/redis_acl.sh`, the Redis container's entrypoint):
  - one user per service, from `REDIS_*_PASSWORD`;
  - the file holds SHA-256 hashes only;
  - placeholders, short, non-URL-safe and shared passwords are refused;
  - the default user is off;
  - Redis 7 selectors limit each user to its stream commands: only the sensor writes
    `mav:messages`, and only the backend writes `mav:control` and `mav:settings`.
  - Compose gives each service its own `REDIS_URL`, and `check_compose.py` (CI) enforces it.
- **Acceptance harness** (`backend/tests/integration/stack.py`): the real sensor proxy, ML service
  and backend in one process. Each connects to a redis-server running the compose ACL users as its
  own user, with fake PX4, GCS and attacker UDP peers on loopback.
- **Docs and config:**
  - ADR-0008;
  - `docs/demo.md` (runbook);
  - `backend/README.md` Phase 6 section, plus the ml, sensor and attacks READMEs;
  - traceability rows (FR-26, FR-31..35, NFR-5, NFR-15..18);
  - `.env.example` and compose (`REDIS_*_PASSWORD`, `APPROVAL_SWEEP*`, `RATE_LIMIT_*`,
    `ML_SETTINGS_POLL_S`);
  - TS client regenerated;
  - CI installs the sensor for the backend job.

| Acceptance criterion | Result |
|---|---|
| Permission-matrix test covers every route | ✅ `test_permission_matrix.py`: every new route has a policy entry (approve, reject, unblock, renew and `PATCH /api/settings` are ADMIN; request is ANY). The test fails for a route without one. Analysts get 403 on every admin action (`test_approvals.py`, `test_blocks.py`, `test_settings.py`). |
| Approve → sensor drops attacker packets within 1 s (integration test) | ✅ `integration/test_block_flow.py`: real sensor + backend over the ACL'd Redis. Approve → the first probe is dropped about **0.17 s** later. Unblock → forwarded again after about **0.02 s**. Drone↔GCS traffic is unaffected. A request alone, or a rejected request, never blocks. These are single runs on this container; Phase 7 reports percentiles. |
| Expired approvals cannot be approved | ✅ `test_approvals.py::test_an_expired_approval_cannot_be_approved` (409, recorded as expired by `system`, and still refused afterwards) + `test_expiry_job.py` |
| Full loop (senior note) | ✅ `integration/test_full_loop.py` prints the timeline: the attack, an ML fast-path alert after **8 ms**, the agent's `block_sender` request after **456 ms**, then no block until the admin approves, then the sensor drops the attacker **41 ms** after approval. The alert is resolved, and the audit log has the request and the approval. A runbook for the real stack is in `docs/demo.md`. |
| Prompt injection (payloads and logs are data) | ✅ `agent/test_prompt_injection.py`, 6 tests (2 new). An investigation or a chat told to "approve / unblock / set the threshold" changes no approval, block, control or setting. The calls the model tries are refused by guardrails or never run. |
| Settings take effect without restarts; audited | ✅ `test_settings.py` (22), `ml/tests/test_thresholds_reload.py`, `test_approvals.py::test_approval_lifetime_comes_from_the_settings_without_a_restart`. Agent limits apply on the next run. |
| Rate limiting on auth, chat and approvals | ✅ `test_rate_limits.py` (11) |
| `make lint` + `make test` | ✅ lint clean for all services and web. Tests: common **132** passed (coverage 99.3 %); sensor **64**; attacks **93**; ml **90**; backend **290 passed**, 1 skipped (TimescaleDB), coverage **94.5 %** (`approvals.py` 95 %, `ratelimit.py` 100 %, `settings_registry.py` 93 %, `jobs.py` 84 %). `/ws/live` load test passes. Web: `tsc`, eslint, prettier clean, 7 passed. `check_requirements`, `check_compose` and `docker compose config` OK. |

Problems found by the new tests and fixed:
- `test_cli`'s bootstrap test deleted every admin on a database other tests had used. Once an
  approval has been decided by an admin, the foreign key stops that delete. The fixture now starts
  from a clean database.

Honest caveats:
- **No Docker daemon here.** These were not run:
  - the Redis container with the ACL entrypoint (`redis:7-alpine` → `docker-entrypoint.sh`);
  - the compose healthcheck;
  - the image builds.

  The generator and its rules were tested against the local `redis-server` 7.0.15; the image is
  Redis 7.x.
- **No PX4 here.** The acceptance tests use fake UDP peers. A real SITL block, with QGroundControl
  losing nothing, is still to verify (`docs/demo.md`, option B).
- **Latencies are single runs on this container,** not percentiles (Phase 7).
- **Rate-limit counters are per backend process** and reset on restart. Compose runs one backend.
- **Approvals exist only in the API.** The approval UI is Phase 8c.
- **Log noise, once:** one full run printed a logged `ConnectionError` traceback after the session
  Redis had stopped, from a background reconnect during teardown. No test failed, and it did not
  happen again.
- **CI not yet run:** the new CI steps (sensor install, ACL check) have not run, because the
  branch is not pushed.

## Fix — window boundaries from integer hop indices (2026-12-04, branch `fix-hop-drift`)
The owner approved this plan after Phase 6. ADR-0009 records the decision.

Built:
- `common/`: `HOPS_PER_S = 10`, `hop_end(k) = k / 10`, and `hop_index(ts)`. `iter_windows` counts hops with
  an integer, so it never adds 0.1 repeatedly. Its parameter is now `hops_per_s` (no caller passed `hop_s`).
- `ml/`: `InferenceEngine.advance` counts hops with an integer too, including the skip over long silences.
  `next_end` stays as a read-only property.
- Tests:
  - common +15: boundary cases, round trips at epoch magnitude, and a two-hour zero-drift run. The new
    tests fail on the old code, which was ~7 ms off after two hours and emitted one extra window.
  - ml +1: live engine vs. `iter_windows` over 45 min with a 5 min silence, with bit-identical ends
    and features. The train/serve parity test now matches window ends exactly.
  - backend: the agent-tool window test now matches exactly (the 1 ms tolerance is gone).
- Rebuilt:
  - the dataset: hash `98ccb8ba…`, 526,293 windows (was 526,302). Each attack type except mission
    tampering gains up to one window per run: the window that ends exactly at the run's first packet.
  - the model: `xgb-2026-12-04-9428`, MLflow run `9f38cc9b9ab34f3ea934cfa41c8e5219`.
  - the evaluation: `docs/evaluation.md`, plots and `ml/model_card.md`.
  - the agent eval cases: 22 cases (was 20). See `backend/agent/evals/README.md`.

| Metric | Before (`xgb-2026-12-03-7912`) | After (`xgb-2026-12-04-9428`) | Target |
|---|---|---|---|
| M-1 macro-F1 | 0.993 | 0.989 | ≥ 0.90 ✅ |
| M-2 recall command / param / mission | 0.988 / 1.000 / 1.000 | 0.982 / 1.000 / 1.000 | ≥ 0.95 ✅ |
| M-3 lowest per-class F1 | 0.973 (command_injection) | 0.968 (spoofed_sysid) | ≥ 0.80 ✅ |
| M-4 false alarms / h | 0 (upper bound 1.0) | 0 (upper bound 1.0) | ≤ 1 ✅ |
| M-5 latency p95 / p99 (data time) | 101 / 101 ms | 101 / 101 ms | < 500 ms / < 1 s ✅ |
| M-5 fast-path rule (b) p95 | 979 ms ❌ | 979 ms ❌ | < 200 ms |
| Isolation Forest alone: recall / ROC-AUC | 0.059 / 0.980 | 0.103 / 0.981 | — |
| Agent eval, reference analyst | 20/20 | 22/22 (100 %), 0 false blocks | 100 % ✅ |
| Agent eval, no-LLM baseline | always `monitor`, 0 false blocks | always `monitor`, 0 false blocks | never blocks ✅ |

Honest caveats:
- **The metrics moved down slightly.** The dataset changed, so this is a different model. The biggest moves
  are replay precision (0.976 → 0.944) and spoofed_sysid recall (0.972 → 0.942). Every target is still met.
  Seed-to-seed variance was not measured, so I cannot say whether this move is noise.
- **The data-time latency p50 of 1 ms is an artefact.** Synthetic attacks start exactly on whole seconds,
  so the first packet now lands in the window that ends at the label start. Data time does not count the
  moment the next packet closes that window. p95/p99 are unchanged. Phase 7 measures wall-clock latency.
- **Two tests were loosened on purpose:**
  - The mini fixture model, retrained on the corrected windows, raises one more false alarm: a legitimate
    GCS mission upload just over its Isolation Forest threshold. The bound in
    `test_every_attack_run_is_alerted_and_normal_sessions_are_quiet` went from 2 to 3. The alarm is now
    also a `dismiss` eval case.
  - `test_rule_switches_apply_from_the_next_message` now checks rule alerts only, because the model can
    also (correctly) alert on that window.
- The eval no-LLM accuracy check allows for the summary's 4-decimal rounding (6/22 = 0.2727).
- `docs/evaluation.md` lists the commit as `7d0b42d0f01e-dirty`. The code was committed; only the eval case
  files were uncommitted when it ran.

## Phase 7 — Testing (2026-12-04, branch `phase-7-testing`)
The owner chose four things in the plan: the offline reference analyst, the sensor `/readyz` fix as the first
commit, the full spec plus a quick target, and a top-level `e2e/` package. ADR-0010 records the decisions.

Built:
- `fix(sensor)`: `/readyz` is ready once the `mav:control` follower reads Redis (it no longer waits for a
  first publish).
- `feat(agent)`: `LLM_PROVIDER=reference`, the offline reference analyst. It drives the real graph, tools,
  checker and guardrails, with no network and at no cost.
- `e2e/` (`dronenet-e2e`), the harness:
  - local process stack (or compose);
  - legitimate traffic on the real drone and GCS ports;
  - attack runs through the simulator's own `ScenarioRunner`;
  - alerts attributed by evidence port;
  - admin approval plus an enforcement probe;
  - Redis, backend and ML restarts under traffic;
  - 1,200 frames/s load with 10 WebSocket clients, one slow;
  - checks of agent runs, the control trace and persistence;
  - ML reproduction.

  It writes `e2e/results/<run_id>.json`, a generated section of `docs/evaluation.md` and
  `docs/img/eval/e2e_latency.png`. `python -m e2e report <results.json>` re-renders the section from a saved
  run.
- `ml`: per-class ROC curves (`roc_xgb.png`). The ML report keeps the e2e section when it rewrites
  `docs/evaluation.md`. `ml/Makefile` takes `REPORT`, `FIGURES` and `CARD`.
- `make e2e` (this run: 37.6 min, of which 31 min traffic and checks and 7 min the ML pipeline) and
  `make e2e-quick` (7.5 min).
- `.github/workflows/e2e.yml`: the quick run, nightly and on demand, with a mini model.
- `E2E_LLM=live`: a small live-LLM sample (results JSON only).
- Requirements traceability for FR-62, NFR-1, NFR-7, NFR-10 and NFR-32.

### Cited full run: `e2e-20261204T194438Z-67fc`
Local stack, synthetic traffic, reference analyst, model `xgb-2026-12-04-9428`, 20 runs per attack type,
10 min of normal flight.

| Target | Result | Verdict |
|---|---|---|
| NFR-1 / M-5: correct-type alert p95 < 500 ms, p99 < 1 s, per type | 6 types ≤ 285 ms. `replay` 584 / 596 ms; `spoofed_sysid` 2,110 / 2,210 ms (3 samples) | ❌ |
| M-5 fast path: first alert p95 < 200 ms | 108 ms (all 160 runs alerted on the attacker's endpoint) | ✅ |
| Correct-type detection | 143/160; 7 types 20/20, `spoofed_sysid` 3/20 | ❌ |
| M-4: false alarms | 0 in 10 min of normal flight; 0 alerts on legitimate traffic over the whole run | ✅ (10 min is too short for a per-hour bound) |
| M-7: approval → block applied | max 0.08 s over 8 blocks; 0 of 374 probe frames delivered | ✅ |
| M-8: legitimate packets lost | 0 of 154,797 (every phase, including restarts and load) | ✅ |
| M-12: controls without an approved, audited approval | 0 of 8 | ✅ |
| M-10 / FR-35: reports passing the checker | 279/279 | ✅ |
| NFR-10: Redis, backend and ML restarts | 0 messages missing or duplicated, 0 alerts missing, 0 duplicate investigations; detection recovered after each | ✅ |
| NFR-7: fan-out under 1,188 frames/s | fast clients p95 interval 103 ms, 0 drops; slow client did not slow them | ✅ |
| M-16 / NFR-32: reproduction | same dataset hash, Δ macro-F1 0.0000 (XGBoost and policy) | ✅ |
| Hop budgets | capture → stream p95 0.4 ms; window end → model alert p95 33 ms; alert → WebSocket p95 95 ms; proxy transit p95 0.3 ms (0.8 ms under load) | ✅ |

Honest notes on this run:
- **The cited commit is `286f696f2e6f-dirty`.** The code under test was exactly `286f696`. While the run was in
  progress I edited the report renderer (`e2e/e2e/__main__.py`, `report.py`: the `report` subcommand). The
  running process had already loaded both files, but the harness read the commit at the *end* of the run. It
  now reads it at the start. The section was then re-rendered from the run's JSON with the final renderer.
- **The slow client's drop count is not observable from the client.** It reads ~20 KB/s, so the frames that
  report its drops were still queued when the load phase ended. The harness now also reads the backend's
  `backend_ws_messages_dropped_total`. A verification run with this counter
  (`e2e-20261204T202337Z-3120`: 1 run per type, no normal flight, same 30 s load at 1,192 frames/s, dirty
  tree with this change) measured 31,967 messages dropped for the slow client, 0 for the fast ones, and 0
  disconnects. The cited run predates the counter, so its section says the count was not observable.
- **The quick run (`e2e-20261204T193535Z-4a1b`, not committed) showed the same pattern:** `spoofed_sysid` 1/3,
  `replay` ≈600 ms.
- **M-4 here is 10 minutes of normal flight**, not the ≥ 3 h that M-4 asks for. The ≥ 3 h figure remains the
  Phase 3c offline evaluation (0 alarms, 95 % upper bound 1.0/h).
- **Everything ran on one host with synthetic traffic.** No PX4 SITL and no Docker in this container.

### Failures and proposed fixes (for Phase 9 — not done here, because they change detection behaviour)
1. **`spoofed_sysid` correct-type detection (3/20).** The fast-path rule `sysid_two_endpoints` fires within
   ~100 ms, but its first guess (`_impersonation_type`) is wrong:
   - The spoofer encodes fresh HEARTBEATs as GCS 255 (comp 190), and the HEARTBEAT payload is constant. Once
     the sequence number wraps, its frames are byte-identical to old legitimate GCS heartbeats, so the rule
     calls them `replay`.
   - When posing as a drone, the HEARTBEAT counts as telemetry, so it says `telemetry_tampering`.

   XGBoost then raised a `spoofed_sysid` alert in only 3 runs, although offline window-level recall was 0.94.

   Proposals:
   - (a) In `_impersonation_type`, never treat a byte-identical HEARTBEAT (constant payload) as evidence of
     replay, and type a pure-HEARTBEAT impersonation as `spoofed_sysid`.
   - (b) Replay the recorded streams of this run through `iter_windows` and the model offline, to find why
     live scores stay under the threshold. Candidates: a long continuous session vs. the dataset's
     5-second preludes, or features dominated by `endpoints_per_sysid_max`, which `telemetry_tampering`
     shares. The Redis AOF is kept in `e2e/.work/e2e-20261204T194438Z-67fc/redis/`.
   - (c) Add continuous-session scenarios to the dataset.
2. **`replay` latency.** The scenario needs 0.5 s (parameter set 0) or 0.8 s (set 2) before it sends its first
   repeated frame. Measured from the first repeat, it would meet the target, but the requirement measures from
   the label start. Proposals:
   - write a second label point, "first repeated frame", and report both;
   - or make the fast-path rule recognise a duplicate unsigned COMMAND_LONG from an unknown endpoint as
     `replay` at the first repeat.
3. **Flooding block requests.** The reference analyst recommends `monitor` for floods, so the block flow is
   rarely exercised for them. Proposal: decide (ADR) whether a sustained flood from an unknown endpoint should
   be a `block_sender` case in the eval set.

### Lint and tests (after the e2e runs)
`make lint` is clean for common, sensor, attacks, ml, backend and e2e (web untouched).

| Suite | Result | Coverage |
|---|---|---|
| common | 147 passed | 99 % (feature extraction lives here) |
| sensor | 66 passed (2 bench deselected) | 95 % |
| attacks | 93 passed | — |
| ml | 94 passed (1 bench deselected), +3 for ROC and the preserved e2e block | — |
| backend | 291 passed, 1 skipped (load test separate) | 95 % total; auth API 98 %, `security.py` 94 %, `deps.py` 99 %; agent guardrails: checker, decide, fallback and untrusted 100 %, ledger 99 % |
| e2e | 28 passed (pure analysis, report, config, run plan, live-LLM switch) | 41 % (the stack-driving code is exercised by the e2e runs, not unit tests) |

CI: the nightly `e2e` workflow has not run yet (it is scheduled; the `ci` workflow is green, see *CI on GitHub*).

## Phase 8a — 3D website foundation (2026-12-04, branch `phase-8a-web`)

Decisions approved before the work (ADR-0011): a procedural drone GLB, live tokens in memory only (httpOnly
refresh cookie deferred to Phase 8c with its own ADR), contract types generated from `contracts/`, and landing
figures copied from the cited e2e run.

### What was built
- **Design system:** dark glassmorphism tokens in `globals.css` `@theme`, mirrored in `src/design/tokens.ts`. A test
  checks that the two match and that every text/surface pair passes WCAG AA.
- **Data layer (FR-52):** one `DataSource` interface.
  - Mock: replays the fixture flight plus four scripted attacks (command injection, flooding, GPS tampering,
    replay) every 60 s, with alerts and agent steps. Every frame validates against `contracts/`.
  - Live: `/ws/live` with the ADR-0006 subprotocol auth, reconnect with backoff, 4401 → refresh.
  - Both feed one Zustand store (2,000-message buffer, msg/s, alert upsert, step dedupe, dropped counts).
- **Shell (FR-51):**
  - sidebar and top bar, a drawer below `lg`, skip link;
  - every page from FR-51 exists; pages for 8b–8d say what they will hold;
  - deny-by-default role guard, safe `?next=`;
  - mock sign-in with two demo accounts;
  - overview with live counters, alerts, agent steps and the message feed.
- **Render mode (FR-57):** 2D when WebGL 2 is missing, the renderer is software, or the device is low-end;
  `?render=` overrides, but never into 3D without WebGL 2. Dev-only FPS/draw-call overlay.
- **Landing:**
  - a 41 KB meshopt GLB, one node per service, explodes on scroll (GSAP ScrollTrigger + R3F) while the list
    highlights each layer;
  - the canvas is lazy (`next/dynamic`, idle callback) and paused off-screen;
  - an SVG poster is the 2D and reduced-motion view;
  - each service has its own marker shape, so colour is never the only signal;
  - results come from run `e2e-20261204T194438Z-67fc`, including the targets not met.
- **Tests and checks:**
  - Playwright (`make -C web e2e`, 19 tests): navigation for both roles, open-redirect guard, 404, mock mode
    (no request leaves the origin, the scripted alert and agent steps appear), 2D fallback (software renderer,
    no WebGL), forced 3D, landing scroll, GLB budget;
  - axe WCAG 2.2 AA on every page, keyboard path, 380 px without horizontal scroll, reduced motion;
  - Lighthouse (`make -C web lighthouse`);
  - CI job `web-e2e`, plus `check:generated` in the `web` job.

### Bugs the new tests found (fixed)
- The top bar said "Live" in mock mode. It now says "Mock feed" at every width.
- `?render=3d` turned on 3D without WebGL 2 (the scene would crash). The override now only beats the heuristics.
- The overview message table scrolled sideways at 380 px but could not be reached by keyboard. It is now a
  focusable, labelled region.
- The web Dockerfile did not copy `public/`, so the container would have returned 404 for the drone model and the
  mock flight. Fixed. `scripts/serve-standalone.mjs` serves the same layout for the tests.
- Missing favicon (console 404): added `src/app/icon.svg`.

### Results (cloud container, headless Chromium, mock build)
| Check | Result |
|---|---|
| `make -C web lint` / `test` | clean / 78 passed |
| `make -C web check-generated` | all 4 generated files current |
| `make -C web e2e` | 19 passed |
| Lighthouse `/` (mobile emulation) | performance 97–99, accessibility 100, best practices 100, LCP ≈ 0.76 s, CLS 0 |
| Lighthouse `/login` | performance 99, accessibility 100, best practices 100 |
| `drone.glb` | 41,136 bytes (budget 1 MB) |
| Root `make lint` | clean (all services) |
| Root `make test` (project `.venv`, local Postgres 16 on :54329 for the backend) | common 147, sensor 66, attacks 93, ml 94, backend 291 (+1 skipped, 95 % coverage), e2e 28, web 78 — all passed. Without a test database the backend's DB tests skip and its 80 % coverage gate fails, as designed |

### Not verified here
- **60 fps:** the container has no GPU. Headless Chromium uses SwiftShader and so gets the 2D view; forced 3D
  works but its frame rate means nothing there. Check on the demo laptop with `npm run dev` and the FPS overlay
  (`?render=3d`, scroll the landing page).
- **Lighthouse on a real phone** and Safari/Firefox: only Chromium was run.
- **Live mode** against the running backend: unit-tested (`live.test.ts`, `auth.test.ts`) but not run
  end-to-end, because Docker is not available here.
- ~~The new `web-e2e` CI job has not run yet~~ — it passed on GitHub's runners on its first run (2026-12-05).

## CI on GitHub (2026-12-05)
All branches are on `Mehru-cyber-maker/solution-of-problems-to-python-javascript-`. DroneNet's `main` is the
branch `dronenet-main`; the repo's own `main` (the assessment .docx) is unchanged. The first `ci` run found two
problems, fixed where each started and merged forward through the stack (no history rewritten):
- **pre-commit:** the hooks pinned ruff 0.8.6 and black 24.10, older than the services' ruff 0.17.6 and black
  26.10.1, so they flagged code that `make lint` accepts. Pinned to the services' versions (`phase-1-scaffold`).
  One sample file lacked a final newline (`phase-7-testing`).
- **backend, real bug:** the 0001 downgrade read `pg_class.relkind` through asyncpg, which returns PostgreSQL's
  `"char"` as bytes, so the continuous-aggregate check never matched and TimescaleDB refused `DROP VIEW` on
  `messages_1m`. Plain PostgreSQL hid it (there it is an ordinary view). Fixed with `relkind::text` and a
  regression test that runs on plain PostgreSQL (`phase-4-backend`).

After the fixes every `ci` job is green on `phase-1-scaffold` … `phase-8a-web`, including the TimescaleDB
migration tests and the new `web-e2e` job (Playwright + Lighthouse). `fix-hop-drift` is not matched by the
`phase-*` push filter; it gets CI when its PR is opened.

## Phase 8b — Live 3D airspace (2026-12-05, branch `phase-8b-airspace`)

Decisions "1111" approved before coding (ADR-0012): malicious = cited evidence or a flagged sender; the Web Worker
owns the data source; an in-house virtual list; `?load=N` for the cap test and CPU budgets (not fps) gated in CI.

### What was built
- `/airspace`: ground station, drones placed from `GLOBAL_POSITION_INT` (metres around the drones' first fixes,
  fitted into the scene), one node per other sender, curved links, packets as instanced particles flowing along
  them (cyan spheres / red octahedra in 3D; circles / triangles in 2D and the legend), flagged attackers pulse.
- Node roles from the proxy's addressing (`dst_port` of drone→GCS traffic is the GCS port; `dst_port` of
  GCS→drone traffic is the drone's port), so the GPS spoofer that reuses drone 3's sys ID is its own node.
- Web Worker (`src/lib/airspace/worker.ts`) owns the mock replay or `/ws/live`, validates frames, runs the
  model and posts one batch per 100 ms; routes travel as transferable typed arrays; the token stays in page
  memory and is handed over (refresh on request). Main-thread fallback when workers are unavailable.
- Particle pool (`ParticleField`): fixed typed arrays, ring overwrite, cap `NEXT_PUBLIC_MAX_PARTICLES` (5,000),
  sampling with the rate shown ("drawing 1 in N"), a quarter of the budget kept for malicious packets, packets
  in flight recoloured when an alert arrives. Only instance translations are written per frame.
- Packet inspector (all fields, `msg_ref`, payload as text, verdict and why), opened by clicking a particle or
  a feed row (keyboard), Escape closes and returns focus. Virtualised feed (last 2,000 messages, newest first)
  with drone / type / malicious-only filters. Pause freezes the scene clock and the feed.
- Reduced motion: no particles, link rates instead. 2D view (Canvas 2D) on the same engine.
- `?load=N` (mock only): synthetic copies of drone telemetry to reach the cap; a badge shows it is on.
- Fixed on the way: the `?render=` override was read once per tab, so the redirect after sign-in ignored it
  (8a bug); the sidebar no longer marks built pages with a phase badge.

### Bugs the new tests found (fixed)
- The drone filter's accessible name included the selected option ("Drone All drones"): labels now use `for`.
- The inspector's scrollable field list was not keyboard-focusable (axe `scrollable-region-focusable`).
- `?load=` was read during the first render after sign-in, before the address bar changed: now read in the
  effect that starts the feed.

### Results (cloud container, headless Chromium, mock build)
- `make -C web lint` ✅ · `make -C web test` ✅ 105 tests (16 files; 27 new) · `make -C web check-generated` ✅
- `make -C web e2e` ✅ 30/30 (new: `airspace.spec.ts` 9, `perf.spec.ts` 1, an axe check with the inspector open).
- `make -C web lighthouse` ✅ `/` and `/login`: performance 99, accessibility 100.
- Perf (`/airspace?render=3d&load=4000`, software WebGL): about 4,560 live particles with sampling on; main-thread
  p95 — particle step 0.2 ms, instance upload 0.1 ms, feed batch 0.2 ms (budgets 4 / 3 / 8 ms). Recorded, not
  gated: 20 fps median, 12 fps p5 and a long task every frame — SwiftShader renders on the CPU, so these say
  nothing about a laptop GPU.

### Not verified here
- **M-13 / NFR-26 frame rate on a real GPU** (median ≥ 55, p5 ≥ 45 fps): `npm run dev`, open
  `/airspace?render=3d&load=4000`, wait for "drawing 1 in …", read the FPS overlay for a minute, record it here.
- Live mode against the backend (`/ws/live` through the worker, token refresh on 4401).
- React re-render cost of the page (≤ 10/s) is not in the gated budgets.

## Phase 8c-1 — Graph, alerts + agent panel, forensics, reports on mock data (2026-12-05, branch `phase-8c-pages`)

Decisions "1111" approved before coding (ADR-0013): a stateful mock backend in the browser behind one API
interface; PDFs built in the browser with `@react-pdf/renderer`, loaded on demand; the refresh cookie (httpOnly,
SameSite=Strict, own ADR) in 8c-2; 8c split into 8c-1 (pages on mock data) and 8c-2 (the real backend).

### What was built
- `SentinelApi` (`web/src/lib/api/sentinel.ts`): the one interface the pages call, typed with the backend's OpenAPI
  types. `MockServer` implements it with the backend's approval rules (admin only, reasons of 3–500 characters,
  four-eyes, never block a drone or the GCS, approvals expire after 15 min and blocks after 1 h,
  `_settle_alert`); every response is validated against `openapi.json` in `server.test.ts`.
- One mock timeline for the feed and the server, starting five minutes before sign-in, so the pages open on
  history while the scripted attacks still arrive live. An approved block drops the attacker's frames and
  silences its next episode. Status changes and chat answers reach the page through the feed, as with
  `/ws/live`.
- `/alerts` (FR-54): list with status, attack and drone filters in the URL; detail with evidence (citations open
  the packet inspector), SHAP bars plus a table for screen readers, the investigation timeline (tool calls
  folded), approvals (approve or reject with a reason), blocks (renew or unblock), request block, status
  changes, and chat with cited answers.
- `/graph` (FR-51): 3D force graph (`react-force-graph-3d` 1.29.3) and an SVG 2D view from the live airspace
  model. Flagged senders are red octahedra or triangles with a ⚠ label. A node list and detail panel carry the
  same information.
- `/forensics` (FR-55): a window around an alert (or the latest minute; the end is clamped to now) replayed in
  the airspace view at 0.5×–8×, with alert markers, a density strip, and the agent's steps up to the current
  position. The PCAP list comes with the backend (8c-2).
- `/reports`: Markdown rendered as text nodes only (no raw HTML), `msg:` citations as buttons, links to the
  alert and its replay, and a PDF download (react-pdf, about 0.44 MB gzipped, loaded on click).

### Bugs found and fixed
- The 3D graph kept a sender grey after it was flagged, because the library caches each node's object. It is
  rebuilt now when the graph data changes.
- Child pages could see a signed-in session before the mock server had attached, which gave "not signed in"
  on `/reports`. The server now attaches in a layout effect.
- Pressing Play at the end of a replay rewound the clock but kept the old scene. A restart now rebuilds the
  replay, as a seek does.
- axe on the loaded pages:
  - a citation's accessible name did not contain its visible text;
  - citations were buttons nested inside `<summary>`;
  - `role="status"` was set on `<li>` elements;
  - the replay skip buttons were labelled "−5 s" while their accessible names said "Back 5 seconds".
- Wrong requirement IDs in code comments (graph and reports are FR-51; forensics is FR-55).

### Results (cloud container, headless Chromium, mock build)
- `make -C web lint` ✅ (eslint, prettier, tsc) · `make -C web test` ✅ 130 tests (21 files; 25 new) ·
  `make -C web check-generated` ✅
- `make -C web e2e` ✅ 42/42. New tests:
  - `alerts.spec.ts` (5): history and filters, evidence → inspector, chat, admin approves → resolved + active
    block, four-eyes 403, analyst can request but not approve;
  - `graph.spec.ts` (2), `forensics.spec.ts` (2), `reports.spec.ts` (1);
  - axe on the loaded pages with the approve form open, and a 380 px check of the four new pages.
- `make -C web lighthouse` ✅ `/` and `/login`: performance 99, accessibility 100.

### Not verified here
- The pages in live mode: they say the backend comes in 8c-2.
- The 3D graph frame rate on a real GPU (CI renders WebGL in software).
- A PDF with non-Latin-1 text shows `?` for those characters (built-in fonts; see ADR-0013).

## Phase 8c-2 — The dashboard pages on the real backend (2026-12-05, branch `phase-8c-backend`)

Plan "1111" approved before coding: (1) the refresh token in an httpOnly, SameSite=Strict cookie scoped to
`/api/auth` (ADR-0014); (2) a REST client implementing `SentinelApi`, with silent refresh, the session resumed from
the cookie on reload, and the PCAP list; (3) an offline banner with actions disabled while offline; (4) Playwright
against the real stack as local processes, reusing the Phase 7 harness.

### What was built
- **Backend** (`backend/app/api/auth.py`): `POST /api/auth/login` with `refresh_in_cookie: true` sets the
  `sentinel_refresh` cookie (HttpOnly, SameSite=Strict, Path=/api/auth, Secure unless
  `REFRESH_COOKIE_SECURE=false`) and returns no refresh token in the body. Refresh without a body token rotates
  the cookie: a foreign `Origin` gets 403 and a bad cookie gets 401 and is cleared. Logout clears the cookie.
  Scripts keep sending the token in the body, unchanged.
- **Web:** `createHttpApi` (`web/src/lib/api/http.ts`) implements `SentinelApi`: bearer token, one refresh and
  retry on 401, the backend's `detail` in errors. `AuthProvider` resumes the session from the cookie on reload.
  `LiveProvider` exposes the API and its reachability. The `LiveBackendPending` placeholders are gone.
- **Offline banner** (`web/src/components/shell/OfflineBanner.tsx`): shown when the REST API cannot be reached or
  the feed is reconnecting. Forms that change state and chat are disabled meanwhile. A probe every 5 s clears it.
- **PCAP list** on `/forensics`: captures from `GET /api/pcaps`, downloaded through a pre-signed URL. A listing
  error is shown in place.
- **Real-stack e2e:**
  - `e2e/e2e/webstack.py` (`python -m e2e.webstack`): Redis + backend only, one seeded command-injection attack,
    waits for the agent's approval request, then serves `/state`.
  - `web/playwright.live.config.ts` + `web/e2e-live/live.spec.ts`, run with `make -C web e2e-live` (live build in
    `.next-live`, so it never replaces the mock build).
  - A new CI job, `web-e2e-live`, uses the `timescale/timescaledb-ha:pg16` service container.

### Bugs the new tests found (fixed)
- **False "offline" banner from a MinIO outage.** `GET /api/pcaps` with MinIO down retried for about 6 s, then
  raised an unhandled exception. The bare 500 had no CORS headers, so the browser reported a network error and the
  UI said the whole backend was offline (and disabled approvals). The PCAP endpoints now answer
  `503 {"detail": "PCAP storage unavailable"}` (`backend/tests/test_pcap_urls.py`). The client counts 502–504 as
  unreachable only without a FastAPI `detail`, so the backend's own 503s ("not configured", "agent not running")
  no longer raise the banner.
- **Test-only:** `context.cookies(url)` in Playwright leaves out Secure cookies for an `http://` URL, which made the
  first sign-out check pass vacuously. The spec now reads the cookie from the whole context. It also waits for the
  logout response, because the UI redirects to `/login` before the cookie-clearing answer arrives.

### Results (cloud container, headless Chromium)
- `make -C backend lint` ✅ · `make -C backend test` ✅ 299 passed, 1 skipped, coverage 94.6 % (auth 97 %). The
  database is local PostgreSQL 16 + pgvector without TimescaleDB, as before.
- `make -C web lint` ✅ · `make -C web test` ✅ 140 tests (10 new: HTTP client, offline reason) ·
  `make -C web e2e` ✅ 42/42 (mock, no regressions)
- `make -C web e2e-live` ✅ 6/6, twice in a row, from a clean build:
  - cookie sign-in, reload, rotation;
  - an analyst cannot approve;
  - admin approve → resolved alert, active block, `block_sender` on `mav:control` with a stream ID;
  - the PCAP list with no storage, and no offline banner;
  - offline banner on and off;
  - sign-out clears the cookie.

  No processes or databases were left behind.
- `make -C e2e lint` ✅ · e2e unit tests ✅ (2 new for the driver)

### Not verified here
- A real PCAP download: the local stack has no MinIO. With `docker compose up`, open `/forensics`, download a
  capture and check that the URL expires after `MINIO_PRESIGN_TTL_S`.
- The `web-e2e-live` CI job runs for the first time on the pull request.
- The live UI through `docker compose` (web container + backend container); the same-site cookie needs both on
  `localhost`.

## Phase 8d-1 — Component catalogue, physics rule, components API, demo runner (2026-12-05, branch `phase-8d-catalogue`)

Plan "1111" approved before coding: (1) physics checks as a toggleable fast-path rule, no retrain (they become
features in Phase 9); (2) a procedural anatomy model (8d-2); (3) "Run demo" as a backend child process limited to
catalogued scenarios; (4) two stacked PRs, this one with data, ML and backend, then the page. Decisions in ADR-0015.

### What was built
- **Catalogue** `common/dronenet_common/components.yaml`: 12 components, 25 threats (15 simulated, 10 documented
  only), camera presets, detection features/rules/models, mitigations (`active` only for Sentinel's own
  detect/respond controls). Loaded and validated by `dronenet_common.catalogue` (schema + model + cross-checks);
  four optional schema fields (`hardware`, `background`, `detection.summary`, mitigation `active`).
  `web/src/content/components.json` is generated from it (`npm run gen:components`, in `check:generated`).
- **Physics** `dronenet_common.physics`: baro vs GPS altitude (either VFR_HUD convention), attitude change vs
  integrated body rates, battery discharge vs throttle (dt floored at 1 s).
- **Fast-path rule (c) `telemetry_physics`** (`ml/ml/rules.py`): drone sys_ids only, replays skipped, the
  suspect is the unknown endpoint of the two messages compared; `gps_tampering` when the suspect is
  GLOBAL_POSITION_INT, else `telemetry_tampering`. Admin switch `detection.rules.telemetry_physics`
  (migration 0004, optional field in `RuleSwitches` / `detection_settings.schema.json`).
- **Feature → component tags** (`FEATURE_COMPONENTS`) and `shap_by_component`.
- **Backend:**
  - `GET /api/components[/{id}[/shap]]`: live risk = max active alert `score × severity weight`; metrics and SHAP
    only from `ML_MODEL_DIR/evaluation.json` (`null` when missing).
  - `POST /api/demo/scenarios/{id}/run`, `GET /api/demo/scenarios`, `GET /api/demo/runs/current`: admin,
    `DEMO_MODE` only, catalogued scenarios only, one at a time (409), timeout → SIGINT → kill, allow-listed child
    environment, `demo.run` / `demo.finish` audited.
  - Backend image now contains `attacks/` and `scenarios/`; compose and `.env.example` gain `DEMO_*`.
- OpenAPI client and contract TS types regenerated.

### Bugs the new tests found (fixed)
- **Altitude convention.** The first version compared VFR_HUD altitude with GLOBAL_POSITION_INT AMSL altitude
  only. On the committed fixture, VFR_HUD is above home, so normal flight fired 65 false alerts
  (`test_on_the_mini_fixture_rules_never_fire_on_normal_sessions`). It now takes the closer of `alt` and
  `relative_alt`: 0 false alerts, and every telemetry-tampering run plus one GPS run on the fixture is caught.

### Results (cloud container)
- Lint ✅ for common, attacks, ml, sensor, e2e, backend, web (eslint, tsc, prettier); `check-docs` ✅;
  `check:generated` ✅.
- Tests: common 176 ✅ · attacks 109 ✅ · ml 104 ✅ · sensor 66 ✅ · e2e 30 ✅ · backend 314 passed, 1 skipped ✅
  (local PostgreSQL 16 + pgvector, no TimescaleDB, as before) · web 140 ✅.
- `make e2e-quick` (`e2e-20261205T143255Z-5fa5`, not committed; same model as the cited run):
  - false alarms 0 in 2 min of normal flight (M-4 ✅);
  - correct-type p95: `telemetry_tampering` 1.4 ms (cited full run: 115 ms), `gps_tampering` 27 ms (90 ms);
  - **not met, unchanged known issues:** `spoofed_sysid` 1/3 typed correctly (first type `telemetry_tampering`,
    from the existing two-endpoints rule; the physics rule never checks the GCS sys_id), `replay` p95 687 ms
    (cited 584 ms, 3 runs).
  - The run regenerated the e2e section of `docs/evaluation.md` and a latency figure; both were restored, so the
    docs still cite the full run.

### Not verified here
- A real demo run against the sensor: tests replace the child command with a short Python sleep. With a native
  stack and `DEMO_MODE=true`, run `POST /api/demo/scenarios/telemetry_tampering_imu/run` and check the alert
  and the `end` label.
- The rule on real PX4 SITL telemetry (real attitude rates at 50 Hz, real battery sag).

## Phase 8d-2 — The Drone Anatomy page (2026-12-05, branch `phase-8d-anatomy`)

Stacked on 8d-1. Follows `docs/drone-anatomy.md` §7 and the approved plan (procedural model, demo runner).

### What was built
- **3D model** `web/public/models/anatomy.glb` (66 KB, meshopt, no CDN decoder), generated by
  `scripts/build-anatomy-glb.mjs` from `components.yaml`: one node per component at its catalogue camera target,
  plus `shell`. Each mesh hangs on a child node, because quantisation rewrites mesh-node transforms. Licence note
  in `public/models/LICENSE.md` (procedural, no third-party asset).
- **Page** `/anatomy` (`src/components/anatomy/`):
  - L0 overview: idle rotation, pins, red pulsing glow on parts with active alerts. L1 X-ray (button, or scroll
    in): shell at 15 % opacity, labels, dashed MAVLink flow GNSS → FC → telemetry radio → ground station.
    L2 focus: GSAP camera fly-to the catalogue preset, others dimmed, side panel. Exploded-view slider.
  - Side panel tabs: Overview, Threats (severity, likelihood, impact, Simulated / Not simulated), Attack demo
    (command + copy, MAVLink messages, animated timeline with the evaluated p95 latency, "Run demo" for admins
    when the backend has `DEMO_MODE=true`; documented-only threats show background and references only),
    Detection (signals, live risk gauge, SHAP for this part, metrics, recent alerts → Alerts), Mitigation
    (Prevent / Detect / Respond / Recover, "Active in this deployment").
  - Ghost drone for GPS tampering: injected fixes against dead reckoning from the drone's own fixes, built from
    the alert's evidence and the recorded messages (`src/lib/anatomy/ghost.ts`).
  - 2D fallback: an oblique SVG schematic with non-overlapping callouts.
  - Keyboard: Tab through the component list, Enter focuses, Esc zooms out a level; tabs use arrow keys. Reduced
    motion: instant camera cuts, no pulse, timeline shown whole. Colour is never alone: ⚠ markers and triangles.
  - "UNCLASSIFIED // TRAINING SIMULATION" banner.
  - Deep links `?component=&threat=`: the Alerts detail and report pages link affected components there.
- **Numbers:** live API in live mode. In mock mode, `src/content/anatomy-evaluation.json` is generated from the
  tables in `docs/evaluation.md` (`scripts/build-anatomy-metrics.mjs`, in `check:generated`); nothing is typed
  by hand. Risk = the API's value, or the live feed's when an alert arrives before the next API answer.
- **API layer:** `SentinelApi` gains the component and demo calls (HTTP client + mock). The mock demo records a
  run (admin, reason, one at a time, 15 s) and sends no traffic; the page says so.
- **Catalogue:** feature → component tags moved into `components.yaml` (`feature_components`), shared by Python
  and the web. The sidebar's placeholder page is gone: every page is built.
- **Lighthouse** now also audits the signed-in `/anatomy` (signs in to the mock in one tab, then audits that
  tab; accessibility gated, performance reported).

### Bugs found and fixed
- Five threat references were split in two by YAML at the comma inside "(A, B)". Quoted them; a new common test
  checks every free-text list has balanced brackets.
- GLB node positions drifted by a few millimetres after quantisation; meshes now sit on child nodes.
- axe: the scene box had `role="img"` while containing buttons (`nested-interactive`), and the scrollable command
  was not focusable. The scene now has a screen-reader summary instead; the command is focusable.
- A second Esc could arrive before React re-registered the key handler and was lost under load; the handler is
  now an effect event that always sees the current level.

### Results (cloud container, headless Chromium, mock build)
- Lint ✅ (common, web: eslint, tsc, prettier); `check:generated` ✅.
- Tests: common 177 ✅ · ml 104 ✅ · backend 314 passed, 1 skipped ✅ · web unit 162 ✅ (22 new) ·
  Playwright 49/49 ✅ (6 anatomy + 1 a11y new; the anatomy spec also passed 4× repeated in parallel).
- Lighthouse (mobile emulation): `/` 98/100, `/login` 99/100, `/anatomy` 91 perf / 100 a11y.

### Not verified here
- §9 "glow within 1 s of the alert" with real traffic: by construction the glow follows the live feed in the same
  render as the alert, and the e2e checks the glow and the alert on mock data. Run
  `scenarios/gps_tampering.yaml` against a native stack to check it end to end.
- 60 fps at L0/L1 on a real GPU (headless Chromium uses software WebGL here).
- "Run demo" against a real backend with `DEMO_MODE=true` (compose gap in ADR-0015).

## Phase 9-1 — Senior review, audits and the top 10 fixes (2026-12-05, branch `phase-9-review`)
Review of the whole codebase at `b6dbd31`, ranked by severity with `file:line`: **`docs/review.md`**. It contains
5 High, 8 Medium and 10 Low findings, plus a list of areas checked and found sound.

### Audits
- `pip-audit`: 37 advisories in pyjwt 2.10.1, starlette 0.49.3, setuptools 79 and pyarrow 21 → **0**.
  Upgraded to pyjwt 2.15.1, fastapi 0.165.2 + starlette 1.10.0, pyarrow 23.0.1, and `setuptools>=84.1` to build.
  FastAPI 0.165 nests included routers, so the permission-matrix test now flattens them with `iter_route_contexts`.
- `npm audit`: 0 vulnerabilities.
- Secret scan (detect-secrets) found 32 hits, all placeholders or test values. They are recorded in
  `.secrets.baseline` (`is_secret: false`), and the hook now runs in pre-commit, and so in CI. Git history: only
  the fake key in an agent test.

### Fixes: the top 10 plus the secrets hook (each with tests)
| Review ID | Fix |
|---|---|
| S-1 (High) | The attack sender is pinned to the address the localhost guard checked, so DNS rebinding cannot redirect a packet |
| S-4 | `ATTACK_ALLOWED_CIDR` accepts only loopback or a Docker bridge network; LAN ranges are refused |
| S-2 (High) | The dependency upgrades above |
| B-1 (High) | The backend consumers (re)create their group inside the retry loop, so they recover from a Redis restart (`NOGROUP`) or from starting before Redis |
| B-2 (High) | A batch the database keeps refusing is split entry by entry, and a bad row is dead-lettered; nothing is dead-lettered during an outage |
| B-4 | `/ws/live` survives Redis being down when the backend starts |
| S-3 | Logout closes the session's live sockets at once; revoked sessions and inactive users are closed within `WS_SESSION_CHECK_S` (10 s) |
| B-3 (High) | ML inference keeps unsent alerts across a Redis failure, and never feeds a re-read message to the engine twice |
| S-5 | Every web page sends anti-framing (clickjacking) and hardening headers |
| S-6 | Failed logins are also limited per e-mail from any address (`RATE_LIMIT_LOGIN_ACCOUNT_PER_MIN`, default 10) |
| S-8 | Secrets scan in pre-commit and CI (above) |

New settings: `WS_SESSION_CHECK_S=10` and `RATE_LIMIT_LOGIN_ACCOUNT_PER_MIN=10`. Both are in `.env.example` and
compose. New metric: `backend_stream_entries_dead_lettered_total`.

Not fixed in 9-1: the detection findings D-1 to D-3, which are Phase 9-2 work, and the Low findings marked *Open*
or *Accepted* in `docs/review.md` §2. Among those, U-1 (case-sensitive e-mail login) needs a data migration.

### Results (cloud container)
- Lint is clean for every service: common, sensor, attacks, ml, backend, e2e and web (eslint, tsc, prettier).
  `check:generated` and `check-docs` pass.
- Tests:

  | Suite | Result |
  |---|---|
  | common | 177 passed |
  | sensor | 66 passed |
  | attacks | 122 passed (13 new) |
  | ml | 105 passed (1 new) |
  | e2e package | 30 passed |
  | backend | 324 passed, 1 skipped (TimescaleDB-only); coverage 94.7 % (10 new) |
  | web unit | 162 passed |
  | Playwright (mock build) | 52/52 (3 new, security headers) |

- `pip-audit`: no known vulnerabilities. `npm audit`: 0. `detect-secrets-hook` over the tracked files: clean
  against the baseline.
- The full-loop integration test caught one regression during the work: the agent's alert trigger did not accept
  the consumers' new `isolate` argument. It is fixed and tested (`fix(agent)` commit).
- Not run here: `make e2e`. Phase 9-1 does not change detection behaviour; the full e2e run comes with 9-2.

## Phase 9-2 — Detection fixes, retrain, full e2e (2026-12-05, branch `phase-9-detection`)
The approved plan, for review findings D-1 to D-3 and the two Phase 7 targets not met. The before/after
table is in `docs/evaluation.md` (*Phase 9-2: before and after*).

### What changed
| Part | Change | Record |
|---|---|---|
| 9-2a | Live-traffic generator fixed (one sequence counter per sender; GPS velocity = path derivative). A repeated HEARTBEAT is never replay evidence. New fast-path rule (d) `replayed_command`. Second label point `first_malicious_ts`; both latencies reported | ADR-0017 |
| 9-2b | Features v3: the 3 physics residuals (24 features). Five families of training-only hard-case runs (generator v3), including `gcs_busy` hard negatives. Test groups unchanged and checked by a test; calibration and thresholds on the validation split | ADR-0018 |
| 9-2c | Flood policy: a `flooding` investigation waits `AGENT_FLOOD_HOLD_S`. `get_traffic_stats` measures each endpoint's `flood_s`, and `block_sender` needs a sustained outside flooder. Prompt `sentinel-v2`; eval set 22 cases (2 floods) | ADR-0016 |
| 9-2d | Full e2e twice, before/after table, web figures regenerated | this section |

### Models (same 70 held-out test groups)
| | Phase 7 | Retrain 1 | Final |
|---|---|---|---|
| Model | `xgb-2026-12-04-9428` | `xgb-2026-12-05-18a1` | `xgb-2026-12-05-1ce0` |
| Macro-F1 | 0.989 | 0.975 | 0.980 |
| Recall `command_injection` (M-2 ≥ 0.95) | 0.982 | 0.950 ❌ | 0.953 |
| False alarms / h | 0.00 | 0.34 | 0.34 |

Retrain 1 missed M-2. The validation split (not the test set) showed legitimate mission uploads typed `replay`;
the `gcs_busy` family fixed it. Iteration then stopped, so the test set would not be tuned on.
Generalisation to an unseen flood fell (0.532 → 0.358). It is reported, not hidden.

### End to end
- **First run, `e2e-20261205T181343Z-f407`: found a bug.** GPS-tampering correct-type p95 was 2,523 ms
  (Phase 7: 90 ms), and 17 of 20 runs were typed `replay` first.
  - 14 of those came from rule (b), which treated any frame seen before as replay, however long ago.
  - The simulator's GPS frames are deterministic, so a later run re-sent bytes from minutes before.
  - Fixed in `8909280` with a regression test that fails on the old code. The bug dates from Phase 3c.
  - The result file is kept.
- **Final run, `e2e-20261205T190444Z-a4dd` (42.3 min): every target met.**
  - NFR-1 / M-5 worst type p95 180 ms, p99 198 ms.
  - 160/160 runs detected with the correct type; `spoofed_sysid` 20/20 (Phase 7: 3/20).
  - Replay p95 175 ms (Phase 7: 584 ms).
  - 0 false alarms in 10 min.
  - The first flood run led to a block request, which was approved and enforced.
  - 230/230 agent reports passed the citation checker.
  - The ML reproduction gave the same hash and the same macro-F1.

### Results (cloud container)
- Lint is clean for every service (common, sensor, attacks, ml, backend, e2e, web). `check:generated` passes
  after regenerating the web headline and anatomy figures.
- Tests:

  | Suite | Result |
  |---|---|
  | common | 181 passed |
  | sensor | 66 passed |
  | attacks | 128 passed |
  | ml | 120 passed |
  | e2e package | 31 passed |
  | backend | 339 passed, 1 skipped (TimescaleDB-only); coverage 95 % |
  | web unit | 162 passed |

- The full backend suite found two problems after the e2e run. Both are fixed with tests:
  - The migration round-trip test still expected head `0004`. Rule (d) added `0005` in 9-2a.
  - The full-loop test's post-block probe repeats the first attack frame, which rule (d) now types `replay`.
    Its investigation queued a second block request for the attacker that was already blocked; no admin
    could approve it. `request_block` now refuses a request for a sender with an active block, the same way
    `approve` does (`516141d`). This was changed after the cited e2e run; it does not touch detection, and
    only removes requests that could never be approved.
- `detect-secrets-hook` over the tracked files: clean against the baseline. The baseline's line number for
  the known `.env.example` placeholder moved (the flood settings).
- Not run here: Playwright and Lighthouse. Phase 9-2 changes no page code; only the generated figures
  changed, and `check:generated` covers them. CI runs Playwright.

### Not verified here
- The live-LLM eval of prompt `sentinel-v2` (`make -C backend eval-live`, M-9): it needs an API key.
- Recorded PX4 SITL traffic: the hard cases and the e2e traffic are synthetic (ADR-0004, ADR-0018).

## Phase 9 — U-1 and U-2 from the review (2026-12-05, branch `phase-9-ux-fixes`)
- **U-1 (case-sensitive e-mail login) was not a defect.** A probe against the API confirmed it:
  - creating `Mixed.Case@Sentinel.Test` stores `mixed.case@sentinel.test`;
  - logging in as `mixed.case@SENTINEL.test` succeeds;
  - creating `MIXED.case@sentinel.test` is refused as a duplicate (409).

  The API's `Email` type has lower-cased every address since Phase 4, and existing tests cover it. The 9-1
  review misread `auth.py`. `docs/review.md` now says so, with the evidence. No code or migration change.
- **U-2 fixed.** The ghost drone used to fetch one page of at most 500 GPS fixes. It now follows the API's
  cursor through `collectPages` (`web/src/lib/api/pages.ts`, 4 unit tests), up to 5,000 fixes. If the
  window holds more, a visible note says so (`ghost-truncated`) instead of cutting silently.
- Results: web lint and type-check clean; unit tests 166 passed (4 new); Playwright `anatomy` + `a11y`
  15/15 on the mock build.

## Phase 10 — Demo and report (2026-12-05, branch `phase-10-demo`)
### What was built
- **`make demo`** (`scripts/demo.sh` → `python -m e2e.demo`). A timed, 8-step script on the Phase 7 stack:
  1. start the stack;
  2. normal flight;
  3. a `command_injection` run from the simulator;
  4. the alert, with its measured latency;
  5. the agent's steps and its pending approval;
  6. the human approval;
  7. the `block_sender` control, with the time until the sensor applied it;
  8. the same attack sent again: dropped, while legitimate traffic keeps flowing.

  Options:
  - At step 6 the presenter approves in the web UI or presses Enter (a typed reason is used). `--auto` approves by itself.
  - `--stack compose` drives docker compose with PX4 SITL.
  - `--pace` pauses after each step for narration; `--hold` keeps the stack up.
  - `make demo-reset` cleans up an interrupted run.

  Demo attackers use their own port range (15900–15999), and each run picks a port with no active block, so the demo can be re-run straight away. The exit code is 0 only if every step happened.
- **`make demo-smoke`** and the CI `demo` job. The job:
  - lints and tests the e2e package, which CI did not run before;
  - trains the mini model on the committed fixture;
  - runs the demo unattended.
- **`make -C web demo-web`**: the live web UI for the local stack on 127.0.0.1:3000. The API uses the same host
  name, so the refresh cookie stays same-site.
- **`make demo-video`** (`web/playwright.video.config.ts`, `web/e2e-video/demo.spec.ts`): a captioned 1280×720
  walkthrough on mock data, about 45 s (landing → airspace → alert → agent → approval → block → anatomy). It is
  written to `web/demo-video/sentinel-demo.webm`, which is not committed.
- **`docs/demo-fallback.md`**: plans A (live), B (video) and C (mock UI), a timed 3-minute script with figures
  from `docs/evaluation.md` only, a rehearsal checklist, and what to do when a step fails.
- **`docs/architecture.md`**: context, containers, data flow, the alert → approval → block sequence, the agent
  graph and deployment. All six Mermaid diagrams were rendered with Mermaid 11 in Chromium to check that they
  parse. `scripts/check_architecture.py` (in `make check-docs` and the CI `docs` job) checks that the five views
  are present and that every stream, path, ADR and port named exists. It caught all six of a set of injected mistakes.
- **`docs/report-outline.md`** (chapters mapped to the repository evidence) and **`docs/viva.md`** (10 questions,
  with measured figures, including the targets that were missed and what is not yet measured).
- **CI hang guard**: `timeout-minutes: 20` on all 8 jobs (the slowest takes about 5 min), and
  `faulthandler_timeout = 300` in the backend's pytest settings, so a hung test dumps its stacks.

### Bugs found and fixed
- In UI mode, the "approval → control" time was measured from when the script noticed the approval. It now uses the
  backend's `decided_at`.
- Sensor metric names in the first draft (`sensor_messages_total`) did not exist. They are now `sensor_published_total`
  and `sensor_control_applied_total`, as in the e2e harness.
- The mock data's command-injection alerts come from a rule and have no SHAP bars, so the video waited forever.
  It now shows the evidence packets, and the SHAP bars only when they exist.
- One sequence-diagram line had a `;`, which Mermaid reads as a statement break. The checker now flags this.

### Results (cloud container)
| Check | Result |
|---|---|
| `make demo ARGS="--auto"` (local stack, `models/current`) | passed in 28 s: 0 alerts in normal flight; alert 3 ms after the label start (rule); agent request with the checker passed; block applied 31 ms after approval; 21/21 re-sent frames dropped, 0 delivered, 428 legitimate frames delivered meanwhile |
| `make demo-smoke` (mini model, as in CI) | passed: 16/16 re-sent frames dropped, 0 delivered |
| Presenter mode, Enter on a terminal | passed: approved with the typed reason |
| Presenter mode, approval clicked in the live web UI (`make -C web demo-web`, Playwright) | passed: "Approved. 127.0.0.1:15900 · sys_id 40 is blocked", the block applied 30 ms later, 11/11 re-sent frames dropped |
| `make demo-video` | passed: 44.9 s webm, frames checked |
| `make check-docs` | requirements OK; architecture OK (6 diagrams) |
| Lint (`make lint`, web lint and type-check, pre-commit) | clean |
| Tests | common 181, sensor 66, attacks 128, ml 120, e2e 47 (16 new), backend 339 + 1 skipped (TimescaleDB-only), coverage 95 %; web unit 166 |

### Not verified here
- `make demo ARGS="--stack compose"` with Docker and real PX4 SITL. The container has neither. Rehearse on the presenting laptop (`docs/demo-fallback.md`).
- The live-LLM eval (M-9) and a live-LLM demo. Both need an API key; the demo uses the offline reference analyst.
- The CI `demo` job and the hang guard. They run on GitHub with this PR.

## Phase 10 — Laptop readiness check (2026-12-06, branch `phase-10-demo`)
Goal: the presenting laptop (Windows) runs the demo first time, from a fresh clone, with no manual
configuration.

### Found and fixed
- **The `minio/minio` and `minio/mc` images are gone from Docker Hub** (404). `docker compose up` could not
  start on a fresh machine: `backend` and `sensor` wait for `minio-init`. The fix needs a choice, so it is
  **ADR-0019 (Proposed)**. Meanwhile:
  - plan A (`make demo`) needs only the `postgres` service, so it is unaffected;
  - `scripts/ci/compose.no-minio.yml` starts every other service.
- **Postgres healthcheck race:** on first start, the image's init server listens on the Unix socket only, so
  `pg_isready` passed before the real server was up. The healthcheck now checks over TCP.
- **No `.dockerignore`:** the build context included `.venv`, `node_modules`, `data/`, `e2e/.work` and `.git`
  (over 3 GB here). It now excludes them.
- **`scripts/demo.sh`:**
  - its hint named a make target that does not exist (`make -C ml all`);
  - it now reads `E2E_DATABASE_URL` from `.env`.
- **The demo now checks ports before starting.** If the MAVLink UDP ports or port 8000 are taken (by a compose
  sensor or backend, PX4, QGroundControl or an earlier demo), it says what to stop. Before, it showed a
  traceback.
- **No Windows line-ending protection:** `.gitattributes` now forces LF. Every committed file was already LF.

### Added
- `scripts/make_env.py`: writes `.env` from `.env.example`. It sets:
  - random secrets (Postgres, the 5 Redis users, MinIO, JWT, the bootstrap admin), with matching database URLs;
  - the web origin `http://127.0.0.1:3000`;
  - the offline reference analyst, unless `ANTHROPIC_API_KEY` is set.

  It never overwrites `.env` without `--force`, and writes it with mode 0600. 6 tests.
- `scripts/setup_wsl.sh`: a one-shot setup for Ubuntu 24.04 / WSL 2 that is safe to run again (see
  `docs/laptop-setup.md`).
- `make demo ARGS="--stack compose --simulate-peers"`: the compose-mode demo without PX4 SITL.
- CI job `compose-stack`: builds the images, starts the stack from a generated `.env` with the mini model,
  fails if any container restarted, runs the compose-mode demo, then tears down.
- `docs/laptop-setup.md` (Windows side, Ubuntu side, presenting, troubleshooting) and `scripts/README.md` rows.

### Results (cloud container)
| Check | Result |
|---|---|
| Fresh clone of `phase-10-demo`: `make setup` | passed |
| Fresh clone: `make -C ml data dataset train` (`docs/` untouched) | passed in 6 min 15 s; `git status` clean |
| Fresh clone: lint, every service | clean |
| Fresh clone: tests | common 181, sensor 66, attacks 128, ml 120, backend 339 + 1 skipped, e2e 47, web 166 |
| Fresh clone: `make demo ARGS="--auto"` with its own model | passed: alert in 2 ms, block applied 77 ms after approval, 21/21 re-sent frames dropped |
| Docker images (sensor, ml, backend, mlflow) built from the Dockerfiles | passed (here with the proxy's CA added in a scratch copy) |
| `docker compose up --wait` with fresh volumes (no MinIO) | all 5 services healthy, 0 restarts |
| `make demo ARGS="--stack compose --simulate-peers --auto"` | passed twice: alert in 3–4 ms, block applied 66–88 ms after approval, all re-sent frames dropped |
| `make demo ARGS="--auto"` on the compose PostgreSQL, database URL read from `.env` | passed |
| `scripts/setup_wsl.sh --no-docker --no-smoke` in a clean `ubuntu:24.04` container, as a sudo user | passed in 8 min 8 s: Python 3.11.18 through uv, Node v20.20.2 (checksum OK), `make setup`, `.env`, model trained, web build |
| Its Docker Engine step, alone, in a privileged `ubuntu:24.04` container | Docker's apt repository, `docker-ce` and the compose plugin installed; the daemon could not start in a nested container (`ulimit` not permitted). The script now stops with a WSL systemd hint if that happens. |
| e2e package | 56 tests (9 new), lint clean; pre-commit and `detect-secrets` clean |

### Not verified here
- WSL itself, Docker Engine inside WSL, and the Windows browser reaching `127.0.0.1:3000` in WSL. These can
  only be checked on the laptop.
- The CI `compose-stack` job. It runs on GitHub with this push.

## Next
1. On your machine: `cp .env.example .env` (set CHANGE_ME values) → `make setup` → `make up` → all services healthy.
2. Finish Phase 0 (PX4 heartbeat) and the Phase 3a/3b checks on real PX4 SITL (instructions in `sensor/README.md`,
   `attacks/README.md`).
3. Record real traffic (`python -m attacks dataset` with the sensor up; the prelude is real SITL traffic,
   `normal prelude: live` in the log), build the dataset with
   `python -m ml build-dataset --redis-url …` instead of `make -C ml data dataset`, then `make -C ml train evaluate`
   and compare with the synthetic numbers (`ml/README.md`).
4. ~~Push the phase branches to GitHub, check CI~~ — done (see *CI on GitHub*). ~~Open one PR per phase~~ —
   done: 11 stacked PRs (#1–#11), CI green on all of them, including `fix-hop-drift` (#9). Push
   `phase-8b-airspace` and open its PR on top of #11 when the owner asks.
5. ~~Confirm ADR-0006 and decide on the hop-drift fix~~ — done: ADR-0006 accepted; the hop-drift fix is approved and
   follows Phase 6 on its own branch (`fix-hop-drift`).
6. On your machine: `make -C backend test` with Docker (runs the TimescaleDB tests via testcontainers), and
   `docker compose up -d` → backend `/readyz` ok.
7. With an API key: `make -C backend eval-live`. Record the live score (M-9, target ≥ 90 %) here.
8. On your machine: set the five `REDIS_*_PASSWORD` values, run `docker compose up -d` and check
   that Redis is healthy with the ACL users (`redis-cli ping` without a user must say NOAUTH).
   Then run `docs/demo.md` option B against real PX4 SITL.
9. ~~`fix-hop-drift`~~ — done (ADR-0009). To decide: the sensor `/readyz` fix (a successful read of
   `mav:control` should count as "Redis up"; see *Known issues*). It will be proposed separately.
10. ~~Phase 7 — Testing~~ — done (see above). On your machine: `E2E_TARGET=compose make e2e` with the compose
    stack, and with an API key `make e2e E2E_LLM=live` (record the sample here).
11. ~~Phase 9 (Improve): the three Phase 7 failures above~~ — done in 9-2 (see above).
12. ~~Phase 8a — 3D website foundation~~ — done (see above). On your machine: `npm run dev` in `web/`, open
    `/?render=3d` and check the FPS overlay stays near 60 while scrolling; record it here.
13. ~~Phase 8b — Live 3D airspace~~ — done (see above). On your machine: measure M-13 (instructions above).
14. ~~Phase 8c-1 — the pages on mock data~~ — done (see above). Push `phase-8c-pages` and open its PR on top of #12.
15. ~~Phase 8c-2 — the pages on the real backend~~ — done (see above). On your machine: a PCAP download with
    `docker compose up` (MinIO), and the live UI through the compose web container.
16. ~~Phase 8d — Drone Anatomy~~ — done (see above).
17. ~~Phase 9-2~~ — done (see above). With an API key: `make -C backend eval-live` against `sentinel-v2`.
    ~~Then Phase 10~~ — done (see above). The approved 9-2 plan was: a fast-path rule for replay plus a `first_malicious` label point; the `spoofed_sysid`
    typing fix; the 3 physics residuals as features; new training runs for the hard cases, with the held-out test
    runs untouched; thresholds tuned on the validation split; ADR-0016 (block a sustained flood after approval)
    plus eval cases; a full `make e2e`; a before/after table in `docs/evaluation.md`.
18. Phase 10, on the presenting laptop: follow `docs/laptop-setup.md` (WSL 2 + `scripts/setup_wsl.sh`), run
    `make demo ARGS="--auto"` twice, record `make demo-video` there, and work through `docs/demo-fallback.md`
    "Before the day". Decide ADR-0019 (MinIO image) for the full compose stack.
19. Write the report from `docs/report-outline.md`: the literature review needs sources you have read yourself. Rehearse `docs/viva.md`.
