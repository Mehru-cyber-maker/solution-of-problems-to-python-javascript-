# e2e — full-stack evaluation (Phase 7)

`make e2e` runs the whole of DroneNet Sentinel and measures what the requirements promise:
- the sensor proxy;
- ML inference;
- the backend with the Sentinel agent;
- Redis and PostgreSQL;
- WebSocket clients.

It writes:
- `e2e/results/<run_id>.json`;
- a generated section of [`docs/evaluation.md`](../docs/evaluation.md) that cites the run ID and
  commit (FR-62);
- the latency figure `docs/img/eval/e2e_latency.png`.

Design and trade-offs: [ADR-0010](../docs/adr/0010-end-to-end-evaluation-harness.md).

## Run it

```bash
# from the repo root, after `make setup` (the e2e package is installed with the services)
export E2E_DATABASE_URL=postgresql+asyncpg://postgres:<password>@127.0.0.1:5432/postgres
make e2e-quick   # ~8 min: 3 runs per attack type, 2 min normal flight, no ML reproduction
make e2e         # ~40 min: 20 runs per type, 10 min normal flight, ML reproduction
make e2e E2E_LLM=live   # a live-LLM sample (needs ANTHROPIC_API_KEY): results JSON only
```

Requirements for the default local stack (`E2E_TARGET=local`, no Docker):
- `redis-server` 7 on `PATH`.
- A PostgreSQL 16 server with TimescaleDB and pgvector available. Compose's
  `timescale/timescaledb-ha:pg16` works. A throw-away database `sentinel_e2e_<hex>` is created on
  it and dropped afterwards (`E2E_KEEP=true` keeps it).
- A trained model in `models/current` (`make -C ml pipeline`), or `E2E_MODEL_DIR`.
  `make -C e2e mini-model` trains a small one from `fixtures/synth_mini`.
- UDP ports 14540–14582 and 14550 free on 127.0.0.1. The harness binds the drones' and the GCS's
  ports itself, so stop PX4 SITL and QGroundControl first.

`E2E_TARGET=compose` drives `docker compose` instead (developer machine). Every setting is in
[`.env.example`](../.env.example), section "End-to-end evaluation".

Exit code:
- `0`: every measured target is met;
- `1`: at least one is not;
- `2`: the run could not be carried out.

Per-service logs and Redis data stay in `e2e/.work/<run_id>/` (git-ignored).

## What a run does

| Phase | What happens | Checks |
|---|---|---|
| warmup, normal | Legitimate traffic only. The harness plays all 3 drones and the GCS on their real ports. | M-4: false alarms per hour |
| attacks | Every attack type × N runs, interleaved by type, each from a new attacker port, then a quiet gap. | NFR-1 / M-5: latency per type. Correct-type detection. |
| approvals | After the first detected run of each type, the admin approves the agent's block request. The harness then re-sends the attack from the blocked endpoint for 2 s. | M-7: applied < 1 s, frames dropped. M-12: every control traced to an approved, audited approval. |
| resilience | Redis, the backend and ML inference are stopped in turn for 5 s while traffic flows, then restarted. One attack follows each restart. | NFR-10: no message or alert lost or duplicated. Detection recovers. |
| load | A flood at 1,200 frames/s for 30 s, with 10 WebSocket clients, one of them slow. | NFR-7: 100 ms batches. Drops only for the slow client. Proxy transit under load. |
| settle | Waits until the backend has stored every message. | NFR-10, M-10: every agent report passes the checker |
| ML reproduction | `make -C ml data dataset train evaluate` into the work directory, compared with `models/current/evaluation.json`. | M-16 / NFR-32: same dataset hash, macro-F1 within ±0.01 |

All phases also count legitimate frames lost (M-8) and the proxy transit time.

Safety: attacks are sent only by the simulator's own `ScenarioRunner`. Its rules still apply:
- localhost-only targets;
- rate and duration caps;
- an `end` label in a `finally`.

The load phase raises the rate cap to the configured load rate for that one run.

## Web UI against the real stack (Phase 8c-2)

`python -m e2e.webstack` starts only Redis and the backend (`WebStack`, a `LocalStack` with
`services=(REDIS, BACKEND)`). The backend gets `CORS_ORIGIN` set to the web UI's origin and a Secure refresh cookie.
The driver creates an analyst account and publishes a few drone heartbeats plus three unsigned `COMMAND_LONG`
frames from 127.0.0.1:14999 (sys_id 42) to `mav:messages`. These are data written to the local Redis: nothing is
sent over a network. Once the backend has stored them, it publishes the alert that cites them, waits for the
agent's pending approval, and serves `GET /state` (accounts, alert and approval IDs) until it gets SIGTERM. Then it
stops the processes and drops the database. `make -C web e2e-live` runs it through Playwright's `webServer`.

## Layout

| Module | Role |
|---|---|
| `e2e/config.py` | `E2eConfig.from_env`, the topology (mirrors compose) |
| `e2e/stack.py` | `LocalStack` (processes) and `ComposeStack`; start, stop and restart a service |
| `e2e/traffic.py` | `LegitTraffic`: normal flight on the real ports, loss and transit per phase |
| `e2e/runs.py` | The run plan and `AttackDriver` (wraps `attacks.runner.ScenarioRunner`) |
| `e2e/observe.py` | Redis streams (admin), REST client (admin), WebSocket clients (fast and slow) |
| `e2e/phases.py` | `FullRun`: the phases above |
| `e2e/checks.py` | Read-only SQL: agent runs and checker, control trace, persisted IDs |
| `e2e/analysis.py` | Pure functions: attribution, latency, integrity, percentiles |
| `e2e/collect.py` | Recorder + streams + DB → one results document |
| `e2e/report.py` | Verdicts, the Markdown section, the latency figure |
| `e2e/repro.py` | ML reproduction and comparison |

## Develop

```bash
make -C e2e lint test      # unit tests: no services needed (tests/data/results_sample.json)
```
