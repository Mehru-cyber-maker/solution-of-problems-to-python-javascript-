# Backend: FastAPI API, stream consumers, `/ws/live` and the Sentinel agent

**Status:** Phase 6 done.
- Phase 4: the API, persistence, live feed and agent tools.
- Phase 5: the Sentinel agent (LangGraph investigation and chat, ADR-0007).
- Phase 6 (ADR-0008): the approval workflow, blocks enforced through `mav:control`, live admin
  settings (`mav:settings` for the ML service), rate limits and the backend's Redis ACL user.

## What is here
| Path | What it does |
|---|---|
| `app/main.py` | `create_app(cfg)`: routers, CORS (web origin only), request IDs, lifespan (Redis, consumers, live hub) |
| `app/config.py` | `BackendConfig.from_env()`; refuses placeholder/short `JWT_SECRET`, access TTL > 15 min, … |
| `app/db/` + `app/migrations/` | SQLAlchemy 2 models; Alembic `0001`: Timescale hypertable `messages` (1 h chunks, retention), continuous aggregate `messages_1m`, pgvector HNSW on `incidents`, append-only `audit_log` triggers |
| `app/security.py`, `app/deps.py`, `app/api/auth.py` | argon2id, 15-min HS256 access JWT, rotating refresh tokens with reuse detection, deny-by-default role routers |
| `app/api/*` | REST resources (tagged, cursor-paginated, filtered); `/healthz`, `/readyz`, `/metrics` |
| `app/consumers.py` | Consumer group `backend` on `mav:messages`, `mav:alerts`, `agent:steps`: ack after commit, idempotent writes, poison entries skipped and counted |
| `app/live.py` | `/ws/live`: one batch frame per 100 ms per client; slow clients lose `messages` (reported in `dropped`), never alerts or agent steps |
| `app/pcaps.py` | PCAP list + pre-signed MinIO GET URLs (≤ 1 h, default 5 min), signed for the browser-reachable endpoint |
| `app/embeddings.py` | Deterministic 384-dim hashing embeddings for incident similarity search |
| `app/approvals.py` | The approval workflow: request (target from evidence), approve / reject, four-eyes, blocks, unblock / renew, expiry, the ordered `mav:control` outbox |
| `app/jobs.py` | The sweep (`APPROVAL_SWEEP_S`): expire approvals and blocks, retry the outbox, publish a due settings snapshot |
| `app/settings_registry.py`, `app/api/settings.py` | Every admin setting with type, bounds and consumer; validated all-or-none changes; the `mav:settings` snapshot |
| `app/components.py`, `app/demo.py`, `app/api/components.py` | Drone Anatomy (ADR-0015): live component risk (`score × severity weight`), metrics and SHAP from the model bundle's evaluation, and the demo runner (`python -m attacks run` in a child process with an allow-listed environment) |
| `app/ratelimit.py` | Sliding-window rate limits (429 + `Retry-After`) on login, refresh, chat / agent runs, approvals, settings |
| `app/migrations/versions/0003_*` | `blocks` (one active block per sender), `controls.seq` / `published_at` / `block_id`, the Phase 6 settings |
| `agent/tools/` | The six agent tools behind `ToolBackend` (see below) |
| `agent/graph.py`, `agent/chat.py` | The investigation and chat graphs (LangGraph) |
| `agent/llm/` | `LlmClient`: Anthropic (default), Ollama (fallback), scripted (tests); fallback chain and request scrubbing |
| `agent/ledger.py`, `agent/checker.py`, `agent/untrusted.py` | Evidence ledger, citation/number checker, `<untrusted_data>` wrapping |
| `agent/decide.py`, `agent/fallback.py` | Guardrails that turn the model's recommendation into a decision; the deterministic report |
| `agent/service.py`, `agent/runner.py`, `agent/store.py` | Alert trigger (consumer group `agent`), concurrency, `agent_runs` records |
| `agent/evals/` | 20-case eval set, reference analyst, runner (`make eval`) |

### API overview
All `/api/*` routes need a bearer token; admin-only routes are marked. OpenAPI: `http://127.0.0.1:8000/docs`.

| Area | Routes |
|---|---|
| auth | `POST /api/auth/login`, `POST /api/auth/refresh`, `POST /api/auth/logout`, `GET /api/auth/me` |
| users (admin) | `GET/POST /api/users`, `PATCH /api/users/{id}` (changes revoke the user's sessions) |
| traffic | `GET /api/drones[/{id}]`, `GET /api/messages[/{stream_id}]` (filters, cursor), `GET /api/stats/traffic` |
| alerts | `GET /api/alerts[/{id}]`, `GET /api/alerts/{id}/evidence`, `PATCH /api/alerts/{id}` (status + reason, audited) |
| incidents | `GET/POST /api/incidents`, `GET /api/incidents/search?q=`, `GET/PATCH /api/incidents/{id}` |
| approvals | `GET /api/approvals[/{id}]`, `POST /api/approvals` (request a block for an alert: `alert_id` + `reason`), `POST /api/approvals/{id}/approve` and `/reject` (admin, reason) |
| blocks | `GET /api/blocks[/{id}]`, `POST /api/blocks/{id}/unblock` and `/renew` (admin, reason), `GET /api/controls` |
| settings | `GET /api/settings` (values with type and bounds), `PATCH /api/settings` (admin, reason; several keys, all or none) |
| reports | `GET /api/reports[/{id}]` |
| agent | `GET /api/agent/runs[/{run_id}]` (filters: mode, status, alert, conversation), `GET /api/agent/runs/{run_id}/steps`, `POST /api/agent/runs` (investigate now, 202, audited), `POST /api/agent/chat` |
| audit (admin) | `GET /api/audit` |
| pcaps | `GET /api/pcaps`, `GET /api/pcaps/url?object_name=` (audited) |
| components | `GET /api/components` (catalogue + live risk), `GET /api/components/{id}` (threats, live risk, detection metrics from `ML_MODEL_DIR/evaluation.json`, recent alerts), `GET /api/components/{id}/shap` (ADR-0015) |
| demo (`DEMO_MODE=true` only, else 404) | `GET /api/demo/scenarios`, `GET /api/demo/runs/current`, `POST /api/demo/scenarios/{scenario_id}/run` (admin; catalogued scenarios only; one at a time; timeout; audited) |
| live | `WS /ws/live`, subprotocols `["dronenet.v1", "bearer.<access token>"]` (ADR-0006); 4401 = token expired |

### Agent tools (`agent/tools/`, FR-42)
`get_recent_packets`, `get_traffic_stats`, `run_anomaly_model`, `search_similar_incidents`, `block_sender`,
`generate_report`. Arguments and results are strict Pydantic models that embed the data contracts.
`call_tool(backend, name, args, ctx)` validates, runs and counts each call. Rules the code enforces:
- **Only `block_sender` changes state**, and only by creating a *pending* approval (alert →
  `awaiting_approval`, audited). It uses the same code path as an analyst's request
  (`app/approvals.request_block`) and never writes `mav:control`; only an admin's approval does.
- **The block target comes from the alert's evidence packets**: the most frequent sender whose endpoint is
  not a configured drone/GCS endpoint (`SENSOR_*` variables). The model cannot pass a target (the
  arguments are `alert_id` and `reason` only, extra fields rejected). Known endpoints are never targets.
- **Who acts comes from `ToolContext`** (`agent:<run_id>`), set by code, never by the model.
- `run_anomaly_model` imports the `ml` package as a library and scores the window with the same features,
  bundle and SHAP as the inference service. Thresholds: the admin settings (per attack type, then
  global), then `ML_*_THRESHOLD`, then the bundle - the same precedence as the inference service.
- `generate_report` renders deterministic Markdown that cites `msg:<id>`. The agent's text is quoted in its
  own section. The web UI must render reports without raw HTML.

### The Sentinel agent (Phase 5, ADR-0007)
- **Investigation:** every new non-`normal` alert gets one automatic run. The run follows a fixed
  graph: `receive_alert → gather_evidence → analyze → decide → [request_approval] →
  write_report`.
  - Evidence: 5 baseline tool calls made by code, then at most `AGENT_MAX_EXTRA_TOOL_CALLS`
    read-only calls chosen by the model.
  - Analysis: one structured analysis with citations; the checker allows one revision.
  - Decision: code guardrails decide. The model only recommends.
  - Output: a report with an Investigation section (provenance, checker result, guardrails, cost).
- **Never directly:** `block_sender` only creates a pending approval, and its target comes from the
  alert's evidence packets. Packet payloads, STATUSTEXT strings and incident notes reach the model
  only as escaped JSON inside `<untrusted_data>` blocks.
- **Degraded runs:** on an outage, a refusal, an exhausted budget or an error, Sentinel still
  writes a report, built from tool data by code. It recommends `monitor`.
- **Steps** go to `agent:steps` (and on to `agent_steps` and `/ws/live`). Without Redis they are
  written to the database directly.
- **Runs** are recorded in `agent_runs`: status, decision, provider and model, tokens, cost. Price
  overrides: `LLM_PRICES_JSON`.
- **Configuration:** the `LLM_*`, `ANTHROPIC_*`, `OLLAMA_*` and `AGENT_*` variables in
  `.env.example`.
  - With `LLM_PROVIDER=anthropic`, the SDK reads `ANTHROPIC_API_KEY`.
  - The server-side refusal fallback (beta) is on by default; set `ANTHROPIC_SERVER_FALLBACK=off`
    to disable it.
  - `LLM_PROVIDER=none` with `LLM_FALLBACK=none` gives deterministic reports only.
  - `LLM_PROVIDER=reference` runs the rule-based reference analyst of the eval set
    (`agent/llm/reference_llm.py`) offline, through the same guardrails, checker and approvals.
    `make e2e` and key-less demos use it. Runs record provider `reference`, so they are never
    mistaken for a language model.
- **Evals:** `make -C backend eval` (offline; writes `docs/evals/`) and `make -C backend eval-live`
  (real API calls). See `agent/evals/README.md`.

### Approvals, blocks and settings (Phase 6, ADR-0008)
- **Request:**
  - an analyst asks for a block with `POST /api/approvals {alert_id, reason}`, or the agent asks
    with `block_sender`;
  - the target is the alert's first evidence sender that is not a configured drone or GCS
    endpoint;
  - one pending request per alert and target;
  - the alert moves to `awaiting_approval`.
- **Decide** (admin, reason required, audited):
  - **approve** writes a `blocks` row and a `block_sender` control in one transaction, then
    publishes `mav:control` (the sensor drops the sender within 1 s);
  - **reject** leaves the traffic alone and moves the alert to `open` or `dismissed`.
  - **Four-eyes** (`approvals.four_eyes`, on by default): a user's request needs a different
    admin. A manual agent run counts as requested by the user who started it.
- **Blocks:**
  - one active block per sender;
  - `unblock` publishes `unblock_sender`; `renew` publishes a later expiry.
  - Approvals expire after `approvals.ttl_min` (15) and blocks after `blocks.ttl_min` (60). The
    sensor enforces expiry on its own clock, so the backend's sweep only records it.
- **Redis down:**
  - a decision still stands, with `"published": false`;
  - its control waits in the `controls` outbox, and the sweep sends queued controls in decision
    order when Redis returns.
- **Settings** (`PATCH /api/settings`): all or none, a reason, and one audit row per key with the
  old and new value.
  - Detection keys (global and per-attack-type thresholds, fast-path rule switches) are published
    as a full snapshot to `mav:settings`. The ML service applies it within `ML_SETTINGS_POLL_S`.
  - Agent limits and lifetimes apply on the next run or request.
- **Rate limits** (per backend process, `RATE_LIMIT_*_PER_MIN`, 0 = off):

  | Limit | Key | Per minute |
  |---|---|---|
  | login | IP | 5 |
  | refresh | IP | 30 |
  | chat and agent runs | user | 20 |
  | approvals, unblock and renew | user | 30 |
  | settings | user | 30 |

  Over the limit the response is 429 with `Retry-After`.
- **Redis:** the backend connects as ACL user `backend`
  (`redis://backend:<REDIS_BACKEND_PASSWORD>@...`). It is the only service allowed to write
  `mav:control` and `mav:settings` (`scripts/redis_acl.sh`).

## Run
```bash
# from the repo root, once:
make setup                                  # .venv with every Python service (editable)
cp .env.example .env                        # set the CHANGE_ME values (JWT_SECRET: 32+ random chars)
docker compose up -d                        # postgres, redis, minio, mlflow, backend
# or natively, against the compose infrastructure:
.venv/bin/python -m app serve --migrate     # migrate, create BOOTSTRAP_ADMIN_* if no admin, serve :8000
.venv/bin/python -m app create-user --email analyst@example.com --role analyst   # password from stdin
.venv/bin/python -m app openapi --out openapi.json
```
`run_anomaly_model` needs a trained bundle at `ML_MODEL_DIR` (`make -C ml data dataset train`); without one,
the tool reports "anomaly model unavailable" and the rest of the API works.

## Test and lint
```bash
make -C backend lint PYTHON=$PWD/.venv/bin/python
make -C backend test PYTHON=$PWD/.venv/bin/python     # + coverage gate (80 %)
make -C backend load PYTHON=$PWD/.venv/bin/python     # /ws/live at 1,000 msg/s -> bench_results/ws_load.json
```
- **Database:** `TEST_DATABASE_URL=postgresql+asyncpg://user@host:port/postgres` (any server with pgvector;
  a fresh database is created and dropped per run), else testcontainers with
  `timescale/timescaledb-ha:pg16` when Docker is available, else the database tests skip and the
  coverage gate fails. Without TimescaleDB the migration runs with `DB_TIMESCALE=optional`, and the
  `timescale`-marked tests skip (CI runs them).
- **Redis:** a private `redis-server` is started on a free port (`apt install redis-server`).
- No PX4, network or LLM is needed. `tests/agent/` trains a small bundle from `fixtures/synth_mini` (~3 s);
  the agent tests use scripted LLMs (`agent/llm/scripted.py`) and faked Anthropic/Ollama clients.
- `make -C backend eval` runs the offline eval set (needs `TEST_DATABASE_URL` or `EVAL_SERVER_URL`).
- `tests/test_permission_matrix.py` fails when a route is added without an entry in its policy table.
- **Phase 6 acceptance** (`tests/integration/test_block_flow.py`, `test_full_loop.py`):
  - **Setup:** run the real sensor proxy, ML service and backend in one process, with fake PX4,
    GCS and attacker UDP peers on loopback. Each service connects to a `redis-server` running the
    compose ACL users as its own user.
  - **Requirements:** the `sensor` and `ml` packages and `redis-server`.
  - **Timelines:** add `-s` to see them.
  - `tests/integration/test_redis_acl.py` checks the ACL permission matrix and the generator.

## Typed web client
`make api-client` (repo root) exports the OpenAPI document to `web/src/lib/api/openapi.json` and generates
`web/src/lib/api/schema.d.ts` (openapi-typescript); `web/src/lib/api/client.ts` wraps openapi-fetch. CI fails
if either file is stale.

## Dependencies
`dronenet_common` (from `../common`) and `dronenet-ml` (from `../ml`, for `run_anomaly_model`) are installed
next to this package, not declared as pip dependencies, so pip can never resolve them from PyPI
(dependency-confusion guard, ADR-0001). The Docker image installs `common`, `ml` and `backend`.
