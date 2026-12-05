# DroneNet Sentinel — Requirements Specification

| | |
|---|---|
| **Version** | 1.0 (Phase 2) — 2026-12-03 |
| **Status** | Baseline. Changes are made by PR, with a note in `docs/progress.md`; requirement IDs are never reused. |
| **Sources** | `CLAUDE.md` (project guide), `PROMPTS.md` (phases), `docs/drone-anatomy.md`, ADR-0001, ADR-0002 |
| **Priority scheme** | MoSCoW — **M** Must (needed for the final demo and the report), **S** Should, **C** Could (stretch, Phase 11), **W** Won't (explicitly out of scope) |

Decisions taken with the project owner for this version: the system must handle **3 simulated drones** at once;
detection targets are the **balanced** set in §9; the full system runs **locally**, and a **read-only mock-data
web UI** may be published for the examiner.

---

## 1. Problem statement

Small unmanned aircraft and their ground control stations (GCS) talk over **MAVLink**, a lightweight protocol that
in its common configuration (PX4 default) is **unauthenticated and unencrypted**. Anyone who can reach the link
can send commands (arm/disarm, mode change, mission upload, parameter change), replay captured traffic, flood the
link, impersonate the GCS or the drone, or feed the operator false telemetry. MAVLink 2 message signing exists but
is often not enabled, and it cannot tell an operator *what* is happening when something goes wrong.

Operators therefore lack three things: (1) **fast detection** of attacks on the command-and-control link,
(2) a **clear explanation** of each detection that a non-specialist can trust, and (3) a **safe way to respond**
that stops the attacker without a monitoring system ever grounding a drone on its own.

**DroneNet Sentinel** addresses this as a 100%-software research prototype: an inline MAVLink proxy between
simulated PX4 drones and their GCS that detects attacks with rules and machine learning, has an LLM agent
investigate and explain each alert with cited evidence, and enforces a block on the attacker only after a human
administrator approves it — all visualised on a 3D web dashboard.

## 2. Objectives

| ID | Objective | Measured by (§9) |
|---|---|---|
| O1 | Detect the eight MAVLink-level attack types in local simulation, fast and with few false alarms. | M-1 … M-6 |
| O2 | Explain every alert with evidence an analyst can verify (message IDs, statistics, feature attributions). | M-9 … M-11 |
| O3 | Respond safely: block an attacker inline, only after admin approval, without disrupting legitimate traffic. | M-7, M-8, M-12 |
| O4 | Present traffic, alerts, agent reasoning and the drone's attack surface in an accessible 3D web UI. | M-13 … M-15 |
| O5 | Be reproducible and defensible: fixed seeds, run-based evaluation, a rule baseline, one-command results. | M-16, M-17 |

## 3. Scope

### 3.1 In scope
- PX4 SITL simulation of **3 drones** (sys_id 1–3) and one GCS (QGroundControl or a pymavlink GCS script).
- An inline MAVLink UDP proxy (sensor) that forwards, decodes, records and — after approval — blocks.
- A local attack simulator for the 8 attack types in §5, targeting **only** localhost / SITL / the compose network.
- Dataset building, model training and evaluation (rules, anomaly detection, attack classifier, SHAP), MLflow tracking.
- Real-time inference with fast-path rules; alerts per the `mav:alerts` contract.
- A FastAPI backend (auth, storage, WebSocket, approvals, audit) and the LangGraph agent "Sentinel".
- A Next.js 3D dashboard including the Drone Anatomy page, runnable fully on mock data.
- A public, read-only deployment of the web UI in **mock-data mode** for the examiner (no backend, no real traffic).

### 3.2 Out of scope (Won't)
- **RF, hardware and firmware attacks** (GNSS/RC jamming or spoofing over the air, acoustic sensor injection,
  firmware implants): documentation only — background, detection ideas and mitigations; never code, commands,
  SDR tooling or transmission.
- Real aircraft, real radios, or any network other than the local simulation.
- Hosting the backend or live data on the internet; multi-tenant or production deployment.
- Replacing MAVLink 2 message signing. **Sentinel is a detection and response layer, not a substitute for
  signing**; signing is presented as the primary *prevent* mitigation (and optionally demonstrated in Phase 11).
- Autonomous response: the system never blocks, changes parameters or commands a drone without human approval.
- Attacks on the GCS host or operating system; encrypted MAVLink variants.

## 4. Stakeholders and roles

| Role | Who | Needs |
|---|---|---|
| **Admin** | security lead / instructor | approve or reject blocks, tune thresholds and agent limits, manage users, run predefined demos |
| **Analyst** | operator / SOC analyst | watch live traffic, investigate alerts with the agent, chat, request actions, replay incidents, write reports |
| **Examiner** (viewer) | supervisor, viva panel | see the system work (live demo or public mock UI), check that every claim is backed by evidence and tests |
| **Developer** | student | reproducible setup, clear contracts, fast tests |

Roles in the software are only `admin` and `analyst`; the examiner uses the public mock UI or a demo account.

## 5. Attack types and how each is detected

Nine classes (eight attacks + `normal`), from the attack-type enum in `contracts/defs.schema.json` (ADR-0002).

| Class | What it does in SITL | Primary detection signals | Fast-path rule | Affected components |
|---|---|---|---|---|
| `normal` | regular flight, incl. hard negatives: mode changes, mission uploads and parameter reads from the real GCS | — | — | — |
| `command_injection` | unsigned `COMMAND_LONG` / `SET_MODE` / `RC_CHANNELS_OVERRIDE` from a non-GCS sender | unknown sys_id, unsigned command count, command ratio, new source port | unknown sys_id sending commands | `cmp_fc`, `cmp_esc`, `cmp_rc`, `cmp_payload`, `cmp_companion` |
| `replay` | re-sends captured valid frames | sequence repeats / out-of-order `seq`, duplicate payload hash, `time_boot_ms` going backwards | — | `cmp_fc`, `cmp_telemetry` |
| `flooding` | high-rate `HEARTBEAT` / `PARAM_REQUEST_LIST` spam | message rate, inter-arrival mean/std collapse, size entropy | — | `cmp_telemetry` |
| `spoofed_sysid` | attacker uses the real drone's or GCS sys_id | same sys_id from two endpoints, `seq` discontinuity per (sys_id, endpoint) | sys_id seen from 2 endpoints | `cmp_telemetry`, `cmp_companion` |
| `gps_tampering` | altered `GLOBAL_POSITION_INT` / `GPS_RAW_INT` values | physically impossible jumps (speed/acceleration limits), lat/lon vs. integrated velocity residual | — | `cmp_gnss` |
| `param_tampering` | `PARAM_SET` on safety-critical params (failsafes, geofence) from a non-GCS endpoint | param write from unknown endpoint or while airborne, safety-critical param list, change diff | — | `cmp_fc`, `cmp_mission` |
| `mission_tampering` | mission re-upload (`MISSION_COUNT` + `MISSION_ITEM_INT`) mid-flight | upload while airborne, sender endpoint, diff vs. approved mission hash | — | `cmp_mission` |
| `telemetry_tampering` | false IMU / altitude / battery values sent to the GCS | cross-sensor consistency residuals (attitude vs. gyro, baro vs. GPS altitude, discharge vs. throttle) | — | `cmp_imu`, `cmp_baro`, `cmp_battery` |

Detection runs on a **sliding 1 s window with a 100 ms hop**; fast-path rules fire before the window fills.
Component mapping follows `docs/drone-anatomy.md` §5.

---

## 6. Functional requirements

Each requirement's owner phase and planned test are in the traceability matrix (§12).

### 6.1 Sensor — inline MAVLink proxy
| ID | Requirement | Pri |
|---|---|---|
| FR-1 | The sensor shall forward MAVLink UDP traffic in both directions between each of 3 PX4 SITL instances and the GCS, so the GCS can fly every drone through the proxy. | M |
| FR-2 | The sensor shall decode every frame (MAVLink 1 and 2) and record direction, endpoints, sys_id, comp_id, seq, msg type, length and signing flag; undecodable frames shall still be forwarded and published as `BAD_DATA`. | M |
| FR-3 | The sensor shall publish every frame to Redis stream `mav:messages` in the contract format (`contracts/mav_message.schema.json`). | M |
| FR-4 | The sensor shall enforce `mav:control` entries: drop packets from a blocked (src_ip, src_port, sys_id) until unblock or expiry, then forward again. | M |
| FR-5 | The sensor shall **fail open**: if Redis or MinIO is unavailable it keeps forwarding, buffers a bounded amount, reconnects automatically and logs the outage. | M |
| FR-6 | The sensor shall refuse to block a protected endpoint (the configured GCS or a drone endpoint) and log the refused request. | M |
| FR-7 | The sensor shall record rolling PCAP files (default 60 s) and upload them to MinIO with time-range metadata. | S |

### 6.2 Attack simulator (local simulation only)
| ID | Requirement | Pri |
|---|---|---|
| FR-8 | The simulator shall run each of the 8 attack types from a predefined scenario YAML file in `scenarios/`. | M |
| FR-9 | The simulator shall support the 10 additional component scenarios of `docs/drone-anatomy.md` §3 (RC override, motor test, companion, gimbal, geofence, telemetry IMU/altitude/battery, …). | S |
| FR-10 | Every attack run shall write `start` and `end` labels to `mav:labels`; the `end` label is written in a `finally` block, including on Ctrl-C and crashes. | M |
| FR-11 | The simulator shall resolve every target and refuse anything outside 127.0.0.0/8, ::1 and the compose subnet (172.28.0.0/16). | M |
| FR-12 | The simulator shall enforce a maximum packet rate and duration (env-configured) regardless of scenario parameters, and stop on Ctrl-C. | M |
| FR-13 | Scenario runs shall be reproducible from a seed, and parameters (rates, timing, use of real sys_ids) shall vary across runs to avoid trivially separable data. | M |
| FR-14 | A normal-flight generator shall produce scripted missions for 3 drones, including hard negatives (mode changes, mission uploads, parameter reads from the real GCS). | M |

### 6.3 Machine learning and detection
| ID | Requirement | Pri |
|---|---|---|
| FR-15 | The dataset builder shall join `mav:messages` with `mav:labels` into windowed samples labelled by time interval and attacker endpoint, and record a dataset hash. | M |
| FR-16 | Feature extraction shall exist once, in `dronenet_common`, and be used unchanged by training and inference. | M |
| FR-17 | Train/test splits shall be by scenario **run** and time, with whole held-out runs using different seeds/parameters; never random row splits. | M |
| FR-18 | A rule-based baseline shall be evaluated on the same test set and reported next to the ML results. | M |
| FR-19 | An attack classifier (Random Forest or XGBoost) shall predict the 9 classes with calibrated probabilities. | M |
| FR-20 | An anomaly detector (Isolation Forest) shall flag traffic unlike normal flight, including attack variants not seen in training. | S |
| FR-21 | An autoencoder anomaly detector shall be trained and compared with the Isolation Forest. | C |
| FR-22 | Every model shall be logged to MLflow with dataset hash, feature list, parameters, metrics and seed; alerts carry `model_version`. | M |
| FR-23 | The inference service shall score a sliding 1 s window every 100 ms and publish alerts to `mav:alerts` with evidence message IDs, SHAP top features and `affected_components`. | M |
| FR-24 | Fast-path rules shall raise alerts for (a) an unknown sys_id sending commands, (b) one sys_id seen from two endpoints and (c) physically inconsistent drone telemetry (ADR-0015), without waiting for the ML window. | M |
| FR-25 | Alerts shall be de-duplicated: one open alert per (drone, attack type, attacker endpoint); repeats add evidence instead of creating new alerts. | M |
| FR-26 | Detection thresholds shall be read from admin settings (database), not code, and take effect without a restart. | M |

### 6.4 Backend API
| ID | Requirement | Pri |
|---|---|---|
| FR-27 | Users shall log in with email and password and receive a JWT access token (≤ 15 min) and a rotating refresh token; roles are `admin` and `analyst`. | M |
| FR-28 | The backend shall store messages (TimescaleDB hypertable with retention), alerts, incidents, agent steps, approvals and users in PostgreSQL via Alembic migrations. | M |
| FR-29 | The REST API shall list, filter and show alerts, incidents, messages (by ID and time range), reports and traffic statistics. | M |
| FR-30 | WebSocket `/ws/live` shall send batch frames every 100 ms; for a slow client it drops `messages` (never alerts or agent steps) and reports the count in `dropped`. | M |
| FR-31 | An approval workflow shall move requests from `pending` to `approved`, `rejected` or `expired` (default 15 min); only admins decide, and a reason is required. | M |
| FR-32 | Only the approval endpoint shall write to `mav:control`, and the block target shall be derived from the alert's evidence messages — never from LLM text. | M |
| FR-33 | Blocks shall expire (default 1 h) unless renewed; an admin can unblock at any time. | M |
| FR-34 | An append-only audit log shall record every login, approval, rejection, unblock, settings change and demo run with actor, time and reason. | M |
| FR-35 | Admin settings shall cover detection thresholds, agent limits (steps, tokens) and approval/block lifetimes. | M |
| FR-36 | PCAP files shall be downloadable only through short-lived pre-signed MinIO URLs. | S |
| FR-37 | Analysts shall be able to search past incidents by similarity (pgvector). | S |
| FR-38 | The component catalogue API (`/api/components`, `/{id}`, `/{id}/shap`) shall serve `docs/drone-anatomy.md` data validated against `component.schema.json`. | M |
| FR-39 | An admin-only "run demo" endpoint, enabled only with `DEMO_MODE=true`, shall run scenario files listed in the component catalogue and nothing else; every run is audited. | S |
| FR-40 | Every HTTP service shall expose `/healthz`, `/readyz` and Prometheus `/metrics`, and log structured JSON with correlation IDs. | M |

### 6.5 Sentinel agent
| ID | Requirement | Pri |
|---|---|---|
| FR-41 | Each new (de-duplicated) alert shall start an investigation run on a fixed LangGraph graph (receive → gather evidence → analyse → decide → request approval → report). | M |
| FR-42 | The agent shall use only the tools `get_recent_packets`, `get_traffic_stats`, `run_anomaly_model`, `search_similar_incidents`, `block_sender`, `generate_report`; all are read-only except `block_sender`, which only creates a pending approval. | M |
| FR-43 | Every agent step (thought summary, tool call, tool result, decision) shall be persisted and streamed to the UI via `agent:steps`. | M |
| FR-44 | Reports and chat answers shall cite evidence (`msg:<id>`, statistics); an automated checker verifies citations and numbers against tool outputs, allows one revision, and flags remaining failures in the report. | M |
| FR-45 | Packet payloads, STATUSTEXT strings, logs and incident notes shall be passed to the LLM as clearly delimited untrusted data; instructions inside them shall never change the decision or block target. | M |
| FR-46 | Each run shall have a maximum step count and token budget; on budget exhaustion or LLM outage the agent produces a deterministic report and recommends `monitor`. | M |
| FR-47 | Analysts shall be able to chat with Sentinel about live traffic and incidents, with the same citation rules and read-only tools. | M |
| FR-48 | The LLM provider shall be configurable (Anthropic default, Ollama offline fallback). | S |
| FR-49 | An eval set of about 20 recorded alerts with expected decisions shall be kept in `backend/agent/evals/` and its score reported whenever prompts change. | M |
| FR-50 | Each report shall show the token usage and estimated cost of its investigation. | S |

### 6.6 Web dashboard
| ID | Requirement | Pri |
|---|---|---|
| FR-51 | The UI shall provide Landing, Live Airspace (3D), Network Graph (3D), Alerts + Agent panel, Forensics/Replay, Reports, Login and Drone Anatomy pages. | M |
| FR-52 | The whole UI shall run on mock data with `NEXT_PUBLIC_DATA_SOURCE=mock`, with no backend. | M |
| FR-53 | Packets shall be drawn as instanced particles along link curves — normal cyan, malicious red **and** a different shape — capped at 5,000 live particles with sampling and the sampling rate shown. | M |
| FR-54 | The alert view shall show agent steps live, evidence links to the referenced messages, SHAP feature chart, and approve/reject (admin) or request-action (analyst) controls. | M |
| FR-55 | The Forensics page shall replay an incident's messages, alerts and agent steps on a timeline and offer the PCAP download. | M |
| FR-56 | The Drone Anatomy page shall meet the acceptance criteria of `docs/drone-anatomy.md` §9 (zoomable drone, component info, threats, simulated-only demos, detection, mitigations). | M |
| FR-57 | The UI shall fall back to a 2D view when WebGL is unavailable or the device is low-end. | M |
| FR-58 | Controls shall be shown according to role; every action is also enforced by the backend. | M |
| FR-59 | A read-only build of the UI in mock-data mode shall be publishable as a public demo link (e.g. Vercel) with no backend and no real traffic. | S |

### 6.7 Operation, evaluation and stretch
| ID | Requirement | Pri |
|---|---|---|
| FR-60 | `docker compose up` (with `.env`) shall start all infrastructure healthy; each service has a Dockerfile and README. | M |
| FR-61 | `make demo` shall run the scripted end-to-end demo: normal flight → attack → alert → agent explanation → admin approval → attack traffic stops. | M |
| FR-62 | `make e2e` shall reproduce the evaluation results; `docs/evaluation.md` cites the run ID and commit. | M |
| FR-63 | MAVLink 2 message signing shall be demonstrated as the *prevent* mitigation, showing which attacks it stops. | C |
| FR-64 | RF, hardware and firmware attacks shall not be implemented in any form (documented only). | W |
| FR-65 | The backend and live data shall not be hosted on the public internet. | W |

---

## 7. Non-functional requirements

Design load: **3 drones × up to 250 msg/s = 750 msg/s** (to be confirmed by measuring PX4 SITL in Phase 3a;
if the measured rate differs, the load-test numbers scale with it and the change is noted here).

### 7.1 Latency and throughput
| ID | Requirement | Target | Pri |
|---|---|---|---|
| NFR-1 | End-to-end detection latency (label `start` → alert published), ML path | p95 < 500 ms, p99 < 1 s, per attack type | M |
| NFR-2 | Fast-path rule detection latency | p95 < 200 ms | M |
| NFR-3 | Latency added by the proxy to forwarded packets | median < 5 ms, p99 < 20 ms at design load | M |
| NFR-4 | Inference time per window | p95 < 30 ms | M |
| NFR-5 | Approval → attacker packets dropped by the sensor | < 1 s | M |
| NFR-6 | Sensor throughput | 2,250 msg/s (3× design load) for 10 min with 0 forwarding loss and bounded queues | M |
| NFR-7 | WebSocket fan-out | 1,000 msg/s input, 10 clients: batches every 100 ms (p95 within ±20 ms), drops reported, a slow client does not slow others | M |
| NFR-8 | Agent investigation time (alert → report) | p95 < 60 s with the LLM; < 5 s on the deterministic fallback | S |

### 7.2 Availability and resilience
| ID | Requirement | Target | Pri |
|---|---|---|---|
| NFR-9 | Fail-open forwarding when Redis/MinIO/backend are down | 0 forwarding loss; publishing resumes ≤ 5 s after recovery | M |
| NFR-10 | At-least-once processing with idempotent consumers | restarting any service loses no alerts; duplicate delivery creates no duplicate alert, approval or block | M |
| NFR-11 | LLM outage or budget exhaustion | every investigation still ends with a report and a `monitor` recommendation | M |
| NFR-12 | Health checks | every service has `/healthz` and `/readyz` (or a compose healthcheck); `docker compose ps` shows all healthy | M |

### 7.3 Security (of Sentinel itself)
| ID | Requirement | Target | Pri |
|---|---|---|---|
| NFR-13 | Role-based access control, deny by default | permission-matrix test covers 100% of routes | M |
| NFR-14 | Credentials and tokens | argon2id password hashes; access JWT ≤ 15 min; refresh rotation and revocation; secrets only from env | M |
| NFR-15 | Human approval for every state-changing action | 0 state changes without an approved, unexpired approval (tests + eval set) | M |
| NFR-16 | Rate limiting | login ≤ 5/min per IP; chat ≤ 20/min per user; HTTP 429 beyond | M |
| NFR-17 | Network exposure | CORS only for the web origin; Postgres, Redis, MinIO and MLflow published on 127.0.0.1 only | M |
| NFR-18 | Stream integrity | Redis requires a password; per-service ACLs so only the backend may write `mav:control` and only the sensor may write `mav:messages` | S |
| NFR-19 | Secret hygiene | no secrets in git (pre-commit `detect-private-key`, `.env` ignored); dependency audit (`pip-audit`, `npm audit`) in CI with no high/critical findings | S |
| NFR-20 | Data minimisation to the LLM | only evidence summaries and simulated traffic leave the machine; never secrets, `.env` values or personal data | M |
| NFR-21 | Attack tooling safety | non-local targets refused (100% of guard test cases); rate and duration caps enforced | M |

### 7.4 Usability, accessibility and UI performance
| ID | Requirement | Target | Pri |
|---|---|---|---|
| NFR-22 | Task efficiency | alert → approval request in ≤ 3 clicks; admin approve/reject in ≤ 2 clicks | S |
| NFR-23 | Perceived usability | System Usability Scale ≥ 70 with ≥ 5 test users (Phase 9) | S |
| NFR-24 | Accessibility | WCAG 2.2 AA: 0 serious/critical axe violations on every page; fully keyboard operable | M |
| NFR-25 | Inclusive motion and colour | `prefers-reduced-motion` honoured; colour never the only signal; usable down to 380 px width | M |
| NFR-26 | 3D frame rate | median ≥ 55 fps and 5th percentile ≥ 45 fps with 5,000 particles on a mid-range laptop (4-core CPU, integrated GPU, 16 GB RAM); WebSocket parsing off the main thread | M |
| NFR-27 | Load performance (mock mode) | Largest Contentful Paint < 2.5 s; drone GLB < 1 MB | S |

### 7.5 Maintainability, observability and reproducibility
| ID | Requirement | Target | Pri |
|---|---|---|---|
| NFR-28 | Test coverage | ≥ 80% for `common/`, sensor feature extraction, agent guardrails and auth | M |
| NFR-29 | Contract consistency | every stream entry validated against `contracts/` in each service's contract test; schema↔model parity test green | M |
| NFR-30 | Code quality gate | lint + tests green in CI on every PR; conventional commits; one branch per phase | M |
| NFR-31 | Observability | JSON logs with `service` and `run_id`/`alert_id`/`approval_id`; `latency_ms` per hop; p50/p95/p99 reported | M |
| NFR-32 | Reproducibility | fixed seeds; `make e2e` reproduces macro-F1 within ±0.01 on the same dataset hash | M |
| NFR-33 | Setup time | fresh clone → running mock UI in ≤ 10 min; → full local stack (PX4 already built) in ≤ 30 min, following the README | S |
| NFR-34 | Portability | Ubuntu 22.04/24.04 (primary); Windows 11 via WSL2 | S |

---

## 8. User stories

Format: *As a … I want … so that …* with acceptance criteria (Given / When / Then).

### Admin
**US-A1 — Approve a block.** As an admin I want to approve the block Sentinel recommends so that the attack stops.
- Given an alert with a pending `block_sender` approval, when I approve it with a reason, then a `mav:control`
  entry is written whose target equals the sender of the evidence messages, the sensor drops that sender's packets
  within 1 s, and the audit log records me, the time and my reason.
- Given an approval older than 15 min, when I try to approve it, then it is refused as expired.

**US-A2 — Reject a recommendation.** As an admin I want to reject a block with a reason so that false positives
never disrupt traffic. *Then:* no control entry is written, the alert moves to `dismissed` or stays `open`, and the
rejection is audited.

**US-A3 — Unblock and renew.** As an admin I want to see active blocks, unblock or renew them so that a mistaken
block is short-lived. *Then:* unblock writes `unblock_sender`; forwarding resumes within 1 s; blocks expire after 1 h unless renewed.

**US-A4 — Tune detection.** As an admin I want to change thresholds and agent limits in Settings so that I can
balance false alarms and recall. *Then:* the new values apply without a restart and the change is audited.

**US-A5 — Manage users.** As an admin I want to create, disable and change the role of users so that only trusted
people can approve. *Then:* a disabled user's tokens stop working; analysts can never reach admin routes (403).

**US-A6 — Run a predefined demo.** As an admin in `DEMO_MODE` I want to run a scenario listed for a component on the
Drone Anatomy page so that I can show an attack live. *Then:* only catalogue-listed scenario files can run; the run
is audited; with `DEMO_MODE=false` the button and endpoint do not exist.

### Analyst
**US-N1 — Watch live traffic.** As an analyst I want a live 3D view of drones, links and packets so that I see what
is normal. *Then:* packets appear within 1 s of capture; malicious packets are red with a distinct shape; the sampling rate is shown when capped.

**US-N2 — Investigate an alert.** As an analyst I want to open an alert and watch the agent investigate so that I
understand the attack. *Then:* I see attack type, score, affected components, SHAP features, evidence messages
(clickable) and each agent step as it happens.

**US-N3 — Ask Sentinel.** As an analyst I want to ask questions in chat so that I can explore traffic without
writing queries. *Then:* every number in the answer cites a message ID or statistic; unverifiable claims are flagged.

**US-N4 — Request an action.** As an analyst I want to request a block so that an admin can decide quickly.
*Then:* a pending approval is created and shown to admins; I cannot approve it myself.

**US-N5 — Replay an incident.** As an analyst I want to scrub an incident timeline and download the PCAP so that I
can do forensics. *Then:* messages, alerts and agent steps line up on one timeline; the PCAP link expires after 5 minutes.

**US-N6 — Read and export a report.** As an analyst I want an incident report with evidence and the decision trail
so that I can hand it over. *Then:* the report lists cited evidence, decisions, approvals, token cost and any flagged claims.

**US-N7 — Explore the attack surface.** As an analyst I want to zoom into the drone, select a component and see its
threats, detection and mitigations so that I understand what each alert means physically. *Then:* documented-only
threats show a "Not simulated" badge and no command or run button.

**US-N8 — Find similar incidents.** As an analyst I want similar past incidents suggested so that I reuse earlier
conclusions. *Then:* the top 5 similar incidents are shown with their similarity score.

### Examiner
**US-E1 — Try the demo without installing anything.** As an examiner I want a public link to the UI on mock data so
that I can explore it myself. *Then:* every page works, it is clearly labelled "Demo data", and it contains no real
traffic, credentials or backend.

## 9. Success metrics

Measured on **held-out scenario runs only** (never on training runs), for 3 drones. Dataset minimum: ≥ 10 runs per
attack type with varied parameters and seeds, and ≥ 3 h of normal flight across ≥ 3 different missions; ≥ 30% of
runs of each class held out.

| ID | Metric | Target | How measured | Phase |
|---|---|---|---|---|
| M-1 | Macro-F1 over the 9 classes (window level) | **≥ 0.90** | `ml/evaluate.py` on held-out runs | 3c, 7 |
| M-2 | Recall for safety-critical attacks (`command_injection`, `param_tampering`, `mission_tampering`) | **≥ 0.95** each | per-class report | 3c, 7 |
| M-3 | Per-class precision, recall, F1 and ROC-AUC | reported for all 9 classes; no class F1 < 0.80 | per-class report | 3c, 7 |
| M-4 | False alarm rate on normal flight | **≤ 1 alert per hour** | alerts on ≥ 3 h held-out normal flight | 3c, 7 |
| M-5 | Detection latency (label start → alert) | **p95 < 500 ms**, p99 < 1 s; fast-path p95 < 200 ms | timestamps on labels and alerts | 7 |
| M-6 | ML vs. rule baseline | ML macro-F1 higher than the baseline; both reported | same test set | 3c, 7 |
| M-7 | Block enforcement time (approval → packets dropped) | < 1 s | integration test | 6, 7 |
| M-8 | Legitimate traffic disrupted by blocks | 0 forwarded GCS/drone packets dropped in the e2e run | sensor counters | 7 |
| M-9 | Agent decision accuracy on the eval set | **≥ 90%** (≥ 18 of 20) | `backend/agent/evals` | 5, 6 |
| M-10 | Citation validity | 100% of citations resolve to real tool outputs; 0 unflagged invented numbers | automated checker over eval reports | 5, 7 |
| M-11 | Report quality | mean ≥ 4/5 on a rubric (correct, evidenced, clear, actionable), scored by the supervisor on 10 reports | rubric sheet in `docs/evaluation.md` | 7, 10 |
| M-12 | Unapproved state changes | **0** (eval set, tests and e2e) | guardrail tests + audit log check | 5, 6, 7 |
| M-13 | 3D frame rate with 5,000 particles | median ≥ 55 fps, p5 ≥ 45 fps | Playwright performance trace | 8b, 9 |
| M-14 | Accessibility | 0 serious/critical axe violations; WCAG 2.2 AA contrast | axe in Playwright e2e | 8a–8d, 9 |
| M-15 | Usability | SUS ≥ 70 (≥ 5 users) | questionnaire | 9 |
| M-16 | Reproducibility | `make e2e` re-run gives macro-F1 within ±0.01 | two runs, same dataset hash | 7 |
| M-17 | Test quality | coverage ≥ 80% on the listed modules; CI green | coverage report | all |

---

## 10. Threat model of Sentinel itself (STRIDE)

What if an attacker targets the monitor? Assets: forwarding path, streams, models, approvals, audit log, credentials,
PCAPs, LLM budget. Trust boundaries: drone/attacker ↔ sensor (untrusted UDP); services ↔ Redis/Postgres/MinIO
(internal); browser ↔ backend (authenticated); backend ↔ LLM provider (external API).

| # | STRIDE | Threat | Impact | Mitigation | Req. |
|---|---|---|---|---|---|
| T1 | **S**poofing | Attacker spoofs the GCS or a drone sys_id so Sentinel blocks the legitimate endpoint (self-inflicted DoS). | GCS loses control link | block matches (ip, port, sys_id) from evidence; protected endpoints can never be blocked; human approval | FR-6, FR-32, NFR-15 |
| T2 | **S**poofing | Stolen or forged admin JWT approves malicious actions. | arbitrary blocks/unblocks | short-lived JWT, refresh rotation, argon2id, rate-limited login, audit | NFR-14, NFR-16, FR-34 |
| T3 | **T**ampering | Process on the host writes fake entries to `mav:control` or `mav:alerts`. | unauthorised block, alert flood | Redis password + per-service ACLs; ports on 127.0.0.1; sensor validates control entries against the contract | NFR-17, NFR-18, NFR-29 |
| T4 | **T**ampering | Training-data poisoning or a swapped model file. | blind spots in detection | data only from labelled local runs; dataset hash + model version in MLflow and in each alert | FR-15, FR-22 |
| T5 | **T**ampering | Prompt injection in STATUSTEXT, payloads or incident notes steers the agent. | wrong decision or target | untrusted-data wrapping; block target from evidence, not LLM text; approval required; injection tests | FR-32, FR-45, NFR-15 |
| T6 | **R**epudiation | Admin denies approving a block, or an analyst denies a request. | no accountability | append-only audit log with actor, reason, time; approvals reference audit IDs | FR-34 |
| T7 | **I**nformation disclosure | PCAPs or traffic exposed via storage or URLs. | data leak | MinIO private; pre-signed URLs ≤ 5 min; RBAC on download | FR-36, NFR-13 |
| T8 | **I**nformation disclosure | Secrets or sensitive data sent to the LLM provider or logged. | credential leak | data minimisation; secrets only in env; log scrubbing; Ollama offline option | NFR-20, FR-48 |
| T9 | **D**enial of service | Flood overwhelms the sensor and stalls forwarding. | drone link loss | forwarding path independent of publishing; bounded queues; fail open; load test | FR-5, NFR-6, NFR-9 |
| T10 | **D**enial of service | Alert storm triggers hundreds of agent runs and exhausts the LLM budget. | cost, slow UI | alert de-duplication; per-run step/token limits; deterministic fallback | FR-25, FR-46 |
| T11 | **D**enial of service | Slow WebSocket client exhausts backend memory. | backend outage | per-client bounded buffers; drop `messages` and report `dropped` | FR-30, NFR-7 |
| T12 | **E**levation of privilege | Analyst reaches admin-only routes or the demo endpoint. | unauthorised approvals or attack runs | deny-by-default RBAC; permission-matrix test; demo endpoint only with `DEMO_MODE=true` | NFR-13, FR-39 |
| T13 | **E**levation of privilege | Demo endpoint abused to run arbitrary attacks or targets. | attack tooling misuse | only catalogue-listed scenario files; localhost guard; caps; audit | FR-11, FR-12, FR-39 |
| T14 | Evasion (ML) | Adversary mimics normal timing and uses the real GCS endpoint. | missed detection | physics/consistency features, anomaly model, fast-path rules; **documented limitation** — signing is the real fix | FR-20, FR-63 |

## 11. Assumptions, risks and mitigations

### 11.1 Assumptions
| ID | Assumption |
|---|---|
| A1 | PX4 SITL (v1.15 or later) with Gazebo, or the headless `none_iris` target, runs 3 instances on the developer laptop. |
| A2 | MAVLink 2 is used and unsigned by default (PX4 default), which is the threat model's worst case. |
| A3 | One GCS controls all three drones; its endpoint is known to the sensor (protected endpoint). |
| A4 | All attack traffic comes from the project's simulator, so labels are exact in time and endpoint. |
| A5 | PX4 SITL sends ≤ 250 msg/s per drone on the GCS link; this is measured in Phase 3a and §7 is updated if wrong. |
| A6 | An Anthropic API key is available for the live agent; without one, the deterministic fallback and Ollama are used. |
| A7 | The demo laptop meets the "mid-range" definition in NFR-26. |

### 11.2 Risks
| ID | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| R1 | PX4 + Gazebo too heavy or unstable for 3 instances | M | H | headless `none_iris`; recorded fixtures for tests; proven in Phase 0 |
| R2 | Synthetic data makes classes trivially separable → inflated scores | H | H | varied parameters, hard negatives, run-based split, held-out parameter sets, rule baseline |
| R3 | Too little normal flight → false-alarm rate cannot be measured | M | H | ≥ 3 h normal flight requirement; automated mission scripts |
| R4 | Detection latency above 500 ms | M | M | sliding window with 100 ms hop; fast-path rules; per-hop latency logs |
| R5 | LLM cost, outage or hallucination | M | M | token budgets, deterministic fallback, citation checker, Ollama |
| R6 | 3D UI too slow on the demo laptop | M | M | instancing, particle cap and sampling, Web Worker parsing, 2D fallback |
| R7 | Scope creep (stretch ideas) delays the core demo | H | H | MoSCoW; Phase 11 only after Phase 10 works |
| R8 | Docker/WSL2 differences on the developer machine | M | M | compose healthchecks, `make config`, documented WSL2 steps |
| R9 | Live demo fails on the day | M | H | `make demo` rehearsed on the presentation laptop; recorded video; public mock UI as plan C |
| R10 | Ethical/legal concern about attack tooling | L | H | local-only guard with tests, no RF/hardware code, documented scope |

---

## 12. Traceability matrix

Phase = owner phase in `PROMPTS.md`. Test = planned test file (or method) that proves the requirement; files are
created in the owner phase. Status is ticked in `docs/progress.md` when the test passes in CI.

### 12.1 Functional requirements
| ID | Pri | Phase | Planned test | Story / metric |
|---|---|---|---|---|
| FR-1 | M | 3a | `sensor/tests/test_proxy.py` (3 links, both directions) + `sensor/tests/test_scripts.py` (`gcs_fly.py` arm/takeoff/land through the proxy) + manual SITL flight | US-N1 |
| FR-2 | M | 3a | `sensor/tests/test_header_decode.py` (fixtures incl. MAVLink 1, signed and corrupt frames) | US-N2 |
| FR-3 | M | 3a | `sensor/tests/test_header_decode.py::test_every_decoded_message_is_contract_valid` + `sensor/tests/test_publisher.py` (schema validation) | NFR-29 |
| FR-4 | M | 3a, 6 | `sensor/tests/test_control.py` + `sensor/tests/test_proxy.py` + `backend/tests/integration/test_block_flow.py` | US-A1, US-A3, M-7 |
| FR-5 | M | 3a | `sensor/tests/test_proxy.py::test_forwarding_continues_when_redis_is_down` + `sensor/tests/test_integration_redis.py` (Redis down) + `sensor/tests/test_pcap.py` (MinIO down) | NFR-9 |
| FR-6 | M | 3a, 6 | `sensor/tests/test_control.py::test_protected_endpoints_are_never_blocked` | T1, M-8 |
| FR-7 | S | 3a | `sensor/tests/test_pcap.py` | US-N5 |
| FR-8 | M | 3b | `attacks/tests/test_scenarios.py` (each of 8 types loads and runs against a fake SITL) | M-1 |
| FR-9 | S | 3b | `attacks/tests/test_scenarios.py::test_component_scenarios_map_to_the_expected_core_type` + `attacks/tests/test_catalogue.py` (every catalogued scenario loads, within caps, local target) | US-N7 |
| FR-10 | M | 3b | `attacks/tests/test_labels.py` (start/end pairing, Ctrl-C, crash) | FR-15 |
| FR-11 | M | 3b | `attacks/tests/test_guard.py` (IPv4/IPv6, DNS names, compose subnet, refusals) | NFR-21 |
| FR-12 | M | 3b | `attacks/tests/test_limits.py` | NFR-21 |
| FR-13 | M | 3b | `attacks/tests/test_reproducible.py` (same seed → same packets) | M-16 |
| FR-14 | M | 3b | `attacks/tests/test_normal_flight.py` + dataset report | M-4 |
| FR-15 | M | 3c | `ml/tests/test_dataset_builder.py` (fixture streams → expected labelled windows, hash) | T4 |
| FR-16 | M | 3a, 3c | `common/tests/test_features.py` (hand-computed values) + `ml/tests/test_inference_engine.py::test_train_serve_parity` | M-1 |
| FR-17 | M | 3c | `ml/tests/test_split.py` (no run appears in both train and test) | M-1 |
| FR-18 | M | 3c | `ml/tests/test_baseline.py` + evaluation report | M-6 |
| FR-19 | M | 3c | `ml/tests/test_classifier.py` (calibration, 9 classes) | M-1, M-2, M-3 |
| FR-20 | S | 3c | `ml/tests/test_anomaly.py` (unseen-variant experiment) | T14 |
| FR-21 | C | 11 | `ml/tests/test_autoencoder.py` | — |
| FR-22 | M | 3c | `ml/tests/test_mlflow_logging.py` (local SQLite store) | M-16 |
| FR-23 | M | 3c | `ml/tests/test_inference_engine.py` (sliding window, contract-valid alerts, components) + `ml/tests/test_service.py` | M-5 |
| FR-24 | M | 3c, 8d | `ml/tests/test_fast_path_rules.py`, `ml/tests/test_telemetry_physics_rule.py`, `common/tests/test_physics.py` | M-5 |
| FR-25 | M | 3c | `ml/tests/test_inference_engine.py::test_dedup_one_alert_per_key_with_growing_evidence` | T10 |
| FR-26 | M | 3c, 6 | `ml/tests/test_thresholds_reload.py` (mav:settings applied without a restart) + `backend/tests/test_settings.py` (snapshot published on change, retried by the sweep) | US-A4 |
| FR-27 | M | 4 | `backend/tests/test_auth.py` (login, expiry, refresh rotation; the web UI's refresh cookie, ADR-0014) + `web/e2e-live/live.spec.ts` (sign-in, reload, sign-out against the real backend) | US-A5 |
| FR-28 | M | 4 | `backend/tests/integration/test_migrations.py` (upgrade/downgrade, testcontainers) | — |
| FR-29 | M | 4 | `backend/tests/test_api_alerts.py`, `test_api_messages.py` | US-N2 |
| FR-30 | M | 4 | `backend/tests/test_ws_live.py` + `backend/tests/load/test_ws_load.py` | NFR-7 |
| FR-31 | M | 6 | `backend/tests/test_approvals.py` (states, reason, admin-only, four-eyes) + `backend/tests/test_expiry_job.py` (15 min expiry) | US-A1, US-A2 |
| FR-32 | M | 6 | `backend/tests/test_approvals.py::test_analyst_requests_admin_approves_and_mav_control_gets_the_evidence_sender` + `::test_a_request_cannot_carry_a_target` + `backend/tests/agent/test_prompt_injection.py` + `backend/tests/integration/test_redis_acl.py` (only the backend writes `mav:control`) | T1, T5 |
| FR-33 | M | 6 | `backend/tests/test_blocks.py` (renew, unblock, ordered outbox) + `backend/tests/test_expiry_job.py` (1 h expiry) | US-A3 |
| FR-34 | M | 4, 6 | `backend/tests/test_audit_log.py` (append-only, logins) + audit assertions in `backend/tests/test_approvals.py`, `test_blocks.py`, `test_expiry_job.py`, `test_settings.py` (request, approve, reject, refusal, expiry, unblock, renew, settings change with old/new), `test_components.py` (demo run start/finish) | T6 |
| FR-35 | M | 6 | `backend/tests/test_settings.py` (registry bounds, validation, agent limits, approval/block lifetimes) | US-A4 |
| FR-36 | S | 4 | `backend/tests/test_pcap_urls.py` (TTL, RBAC, storage outage → 503) | US-N5, T7 |
| FR-37 | S | 4 | `backend/tests/integration/test_incident_search.py` (deterministic embeddings) | US-N8 |
| FR-38 | M | 8d | `backend/tests/test_components.py` (catalogue, live risk, metrics and SHAP from evaluation.json) + `common/tests/test_catalogue.py` (schema-valid, §9 rules, spec parity) | US-N7 |
| FR-39 | S | 8d | `backend/tests/test_components.py` (DEMO_MODE off → 404, admin only, catalogue-only, one at a time, timeout, audit, no secrets in the child env) | US-A6, T13 |
| FR-40 | M | 4 | `backend/tests/test_health_metrics.py` + compose healthchecks | NFR-12, NFR-31 |
| FR-41 | M | 5 | `backend/tests/agent/test_graph.py` (every node emits steps); `backend/tests/agent/test_chat_and_api.py::test_trigger_starts_one_investigation_per_alert_even_when_redelivered` | US-N2 |
| FR-42 | M | 4, 5 | `backend/tests/agent/test_tools.py` (read-only tools; block_sender creates pending approval) | NFR-15 |
| FR-43 | M | 5 | `backend/tests/agent/test_step_sink.py` (contract-valid `agent:steps`, DB fallback); `backend/tests/agent/test_graph.py` (steps persisted once) | US-N2 |
| FR-44 | M | 5 | `backend/tests/agent/test_citations.py` (invented number → revision → flagged; checker unit tests) | M-10 |
| FR-45 | M | 5 | `backend/tests/agent/test_prompt_injection.py` (STATUSTEXT/payload/notes) | T5 |
| FR-46 | M | 5 | `backend/tests/agent/test_budget_and_outage.py` | NFR-11 |
| FR-47 | M | 5 | `backend/tests/agent/test_chat_and_api.py` (tools, citations, history, outage, `POST /api/agent/chat`) | US-N3 |
| FR-48 | S | 5 | `backend/tests/agent/test_llm_fallback.py` (mocked Anthropic and Ollama, fallback chain, cool-down) | T8 |
| FR-49 | M | 5 | `backend/tests/agent/test_evals.py` (offline score gate); `docs/evals/agent-eval-*.md` (`make eval`, `make eval-live`) | M-9 |
| FR-50 | S | 5 | `backend/tests/agent/test_llm_fallback.py::test_cost_line_and_prices`; `backend/tests/agent/test_graph.py` (cost line in the report) | US-N6 |
| FR-51 | M | 8a–8d | `web/e2e/navigation.spec.ts` (every page renders on mock data); 8c: `web/e2e/graph.spec.ts` (2D/3D graph, flagged attacker), `web/e2e/reports.spec.ts` (citations, PDF, no raw HTML) | US-N1 |
| FR-52 | M | 8a | `web/e2e/mock_mode.spec.ts` (no network calls to the backend) | US-E1 |
| FR-53 | M | 8b | `web/src/lib/airspace/particles.test.ts` (cap, sampling rate, shape per class, recolour) + `web/e2e/airspace.spec.ts` (inspector, filters, pause, 3D/2D) | US-N1, M-13 |
| FR-54 | M | 8c | `web/e2e/alerts.spec.ts` (history and filters, evidence → packet inspector, SHAP, agent steps, chat, admin approve → resolved + active block) + `web/src/lib/data/mock/server.test.ts` (responses match the OpenAPI schemas) | US-N2, US-A1 |
| FR-55 | M | 8c | `web/e2e/forensics.spec.ts` (play, speed, marker seek, agent steps at the position) + `web/src/lib/forensics/replay.test.ts`; PCAP list and download through `SentinelApi` (8c-2; `web/e2e-live/live.spec.ts` covers the list with no storage — a real download needs MinIO, see `docs/progress.md`) | US-N5 |
| FR-56 | M | 8d | `web/e2e/anatomy.spec.ts` (§9 criteria) | US-N7 |
| FR-57 | M | 8a | `web/e2e/fallback_2d.spec.ts` (WebGL disabled, software renderer) + `web/src/lib/gpu/capability.test.ts` | NFR-26 |
| FR-58 | M | 8c | `web/e2e/alerts.spec.ts` (analyst requests but cannot approve; four-eyes refusal) + backend permission matrix | NFR-13 |
| FR-59 | S | 10 | deployment checklist in `docs/demo.md` + `web/e2e/mock_mode.spec.ts` against the public URL | US-E1 |
| FR-60 | M | 1, 7 | `make config` in CI + `docker compose up` health check on the developer machine | NFR-12 |
| FR-61 | M | 10 | `scripts/demo.sh` dry run recorded in `docs/demo.md` | M-7, M-8 |
| FR-62 | M | 7 | `make e2e` (`e2e/`, ADR-0010): results in `e2e/results/`, generated section in `docs/evaluation.md` with run ID and commit; `e2e/tests/test_report.py` | M-16 |
| FR-63 | C | 11 | `sensor/tests/test_signing_demo.py` | T14 |
| FR-64 | W | all | PR review checklist: no RF/hardware/firmware attack code (scope in §3.2, ADR-0002) | — |
| FR-65 | W | 10 | deployment checklist: only the mock web UI is public | — |

### 12.2 Non-functional requirements
| ID | Pri | Phase | Planned test | Metric |
|---|---|---|---|---|
| NFR-1 | M | 7 | `make e2e` detection phase, 20 runs per attack type (label start → alert, per type; `e2e/e2e/analysis.py`, `e2e/tests/test_analysis.py`) | M-5 |
| NFR-2 | M | 3c, 7 | `ml/tests/test_fast_path_rules.py::test_latency` + e2e latency report | M-5 |
| NFR-3 | M | 3a | `sensor/tests/bench/test_proxy_latency.py` | — |
| NFR-4 | M | 3c | `ml/tests/bench/test_inference_latency.py` | — |
| NFR-5 | M | 6 | `backend/tests/integration/test_block_flow.py::test_approve_stops_the_attacker_within_1s_and_unblock_lets_it_through_again` (real sensor + backend) + `test_full_loop.py` | M-7 |
| NFR-6 | M | 3a, 7 | `sensor/tests/bench/test_proxy_latency.py::test_throughput_3x_design_load` (2,250 msg/s, `BENCH_LOAD_S=600`) | — |
| NFR-7 | M | 4, 7 | `backend/tests/load/test_ws_load.py` (1,000 msg/s, 10 clients, one slow) + `make e2e` load phase (1,200 frames/s through the proxy, 10 clients, one slow) | — |
| NFR-8 | S | 5, 7 | `backend/tests/agent/test_budget_and_outage.py::test_fallback_time` + e2e timing | — |
| NFR-9 | M | 3a | `sensor/tests/test_integration_redis.py` (0 loss while Redis is down, publishing resumes ≤ 5 s) | M-8 |
| NFR-10 | M | 4, 7 | `backend/tests/test_consumers.py` (redelivery, duplicates, poison entries, restart) + `make e2e` resilience phase (Redis, backend and ML restarted under traffic) | — |
| NFR-11 | M | 5 | `backend/tests/agent/test_budget_and_outage.py` | M-12 |
| NFR-12 | M | 1, 4 | compose healthchecks + `backend/tests/test_health_metrics.py` | — |
| NFR-13 | M | 6 | `backend/tests/test_permission_matrix.py` (every route × role) | — |
| NFR-14 | M | 4 | `backend/tests/test_auth.py` (hash algorithm, TTLs, rotation, revocation; httpOnly SameSite=Strict refresh cookie and its Origin check, ADR-0014) | — |
| NFR-15 | M | 5, 6 | `backend/tests/agent/test_tools.py` + `backend/tests/test_approvals.py` + `backend/tests/agent/test_prompt_injection.py` + `backend/tests/integration/test_full_loop.py` (nothing blocked until an admin approves) + eval set | M-12 |
| NFR-16 | M | 6 | `backend/tests/test_rate_limits.py` (login, refresh, chat/agent runs, approvals, settings) | — |
| NFR-17 | M | 4, 6 | `backend/tests/test_cors.py` + `scripts/check_compose.py` (ports bound to 127.0.0.1) | — |
| NFR-18 | S | 6 | `backend/tests/integration/test_redis_acl.py` (permission matrix on a real redis-server, one writer per stream) + `scripts/check_compose.py` (every service connects as its own user) | — |
| NFR-19 | S | 7 | CI jobs `pip-audit` / `npm audit` + pre-commit `detect-private-key` | — |
| NFR-20 | M | 5 | `backend/tests/agent/test_data_minimisation.py` (no secrets, env values or e-mails in prompts or steps) | — |
| NFR-21 | M | 3b | `attacks/tests/test_guard.py`, `attacks/tests/test_limits.py` | — |
| NFR-22 | S | 8c, 9 | `web/e2e/alert_flow.spec.ts` (click count) | M-15 |
| NFR-23 | S | 9 | SUS questionnaire results in `docs/evaluation.md` | M-15 |
| NFR-24 | M | 8a–8d | `web/e2e/a11y.spec.ts` (axe on every page, keyboard path) | M-14 |
| NFR-25 | M | 8a | `web/e2e/a11y.spec.ts` ("prefers-reduced-motion", "phone width (380 px)") + `web/src/components/landing/Marker.tsx` shapes | M-14 |
| NFR-26 | M | 8b, 9 | `web/e2e/perf.spec.ts` (5,000-particle cap with sampling; main-thread CPU budgets gated in CI, fps recorded; fps on the demo laptop — ADR-0012) + `web/src/lib/airspace/feed.test.ts` (parsing in the worker) | M-13 |
| NFR-27 | S | 8a | `web/scripts/lighthouse.mjs` (`make -C web lighthouse`, CI `web-e2e`) + `web/src/components/landing/landing.test.ts` (GLB < 1 MB) | — |
| NFR-28 | M | all | `--cov-fail-under=80` on the listed modules in CI | M-17 |
| NFR-29 | M | 1+ | `common/tests/test_contracts.py` + each service's contract test | — |
| NFR-30 | M | 1+ | `.github/workflows/ci.yml` required checks | M-17 |
| NFR-31 | M | 3a–7 | `common/tests/test_logging.py` + latency report in `docs/evaluation.md` | M-5 |
| NFR-32 | M | 7 | `make e2e` ML reproduction: rebuild, retrain, re-evaluate, compare with the committed evaluation (`e2e/e2e/repro.py`, `e2e/tests/test_report.py`) | M-16 |
| NFR-33 | S | 10 | timed fresh-clone walkthrough recorded in `docs/demo.md` | — |
| NFR-34 | S | 10 | setup walkthrough on WSL2 recorded in `docs/demo.md` | — |

---

## 13. Glossary
| Term | Meaning |
|---|---|
| MAVLink | Lightweight messaging protocol between drones, GCS and companion computers. |
| PX4 SITL | PX4 autopilot software-in-the-loop: the real flight stack running against a simulator. |
| GCS | Ground control station (QGroundControl or a pymavlink script). |
| sys_id / comp_id | MAVLink system and component IDs identifying a vehicle/GCS and a component on it. |
| Fast-path rule | A deterministic rule that alerts immediately, before the ML window fills. |
| SHAP | Feature attribution method explaining one model prediction. |
| Fail open | On monitoring failure, keep forwarding traffic rather than blocking it. |
| MoSCoW | Must / Should / Could / Won't prioritisation. |
| STRIDE | Spoofing, Tampering, Repudiation, Information disclosure, Denial of service, Elevation of privilege. |
