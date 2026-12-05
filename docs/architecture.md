# Architecture

DroneNet Sentinel sits inline between simulated drones and their ground station. It detects MAVLink attacks
in under 500 ms, has an AI analyst explain each one with cited evidence, and blocks the attacker only after a
human approves.

This page shows the system in five views: context, containers, data flow, the alert → approval → block
sequence, and deployment. The data contracts are the JSON Schemas in `contracts/` (ADR-0001), and the decisions
behind each part are the ADRs in `docs/adr/`. `scripts/check_architecture.py` (part of `make check-docs`) checks
that every diagram is present, and that every stream, path and port named here exists in the repository.

Measured figures quoted here come from `docs/evaluation.md` (e2e run `e2e-20261205T190444Z-a4dd`).

## 1. Context

Who and what Sentinel talks to. The drones and the ground station (GCS) are unchanged: they talk MAVLink over
UDP, and the sensor proxy forwards their traffic. The attack simulator exists only for the local simulation.
It refuses any target outside 127.0.0.0/8, ::1 and the compose subnet.

```mermaid
flowchart LR
    admin(["Admin<br/>approves blocks, settings, users"])
    analyst(["Analyst<br/>reads, chats, requests actions"])
    px4["PX4 SITL drones<br/>(simulated, MAVLink over UDP)"]
    gcs["Ground control station<br/>(QGroundControl or scripts/gcs_fly.py)"]
    attacker["Attack simulator<br/>(local simulation only)"]
    llm["LLM provider<br/>Anthropic API, Ollama (offline),<br/>or the offline reference analyst"]
    sentinel[["DroneNet Sentinel"]]

    px4 <-- "MAVLink / UDP" --> sentinel
    sentinel <-- "MAVLink / UDP" --> gcs
    attacker -- "malicious MAVLink / UDP" --> sentinel
    admin -- "HTTPS + WebSocket (web UI)" --> sentinel
    analyst -- "HTTPS + WebSocket (web UI)" --> sentinel
    sentinel -- "investigation prompts<br/>(packet data wrapped as untrusted)" --> llm
```

## 2. Containers

The five services and the infrastructure they use. Every Python service imports the shared package
`common/` (`dronenet_common`). The Python services exchange data
through Redis Streams only: no service calls another service's internals. That keeps each service testable
on its own, with recorded fixtures.

```mermaid
flowchart LR
    subgraph peers["MAVLink peers"]
        direction TB
        px4["PX4 SITL"]
        gcs["GCS"]
        atk["attacks/<br/>scenario runner"]
    end

    subgraph services["DroneNet Sentinel"]
        direction TB
        sensor["sensor/<br/>inline UDP proxy, decoder,<br/>PCAP writer, block enforcer"]
        ml["ml/<br/>feature windows, fast-path rules,<br/>XGBoost + Isolation Forest"]
        backend["backend/ (FastAPI)<br/>REST + /ws/live, auth, approvals,<br/>settings, agent/ Sentinel (LangGraph)"]
        web["web/<br/>Next.js, React Three Fiber"]
    end

    subgraph infra["Infrastructure"]
        direction TB
        redis[("Redis 7<br/>streams")]
        pg[("PostgreSQL 16<br/>TimescaleDB + pgvector")]
        minio[("MinIO<br/>PCAP files")]
        mlflow[("MLflow<br/>experiments")]
    end

    px4 <-- "MAVLink" --> sensor
    gcs <-- "MAVLink" --> sensor
    atk -- "MAVLink" --> sensor
    atk -- "mav:labels" --> redis
    sensor <-- "mav:messages out<br/>mav:control in" --> redis
    sensor -- "rolling PCAPs" --> minio
    ml <-- "mav:messages, mav:settings in<br/>mav:alerts out" --> redis
    backend <-- "all streams in<br/>mav:control, mav:settings, agent:steps out" --> redis
    backend <--> pg
    backend -- "pre-signed URLs" --> minio
    ml -. "training runs" .-> mlflow
    web -- "REST, WebSocket" --> backend
```

| Container | Responsibility | Key decision |
|---|---|---|
| `sensor/` | Forwards every datagram (fails open, adds < 5 ms), decodes it, publishes it, records PCAPs, drops senders under an approved block | ADR-0003 |
| `attacks/` | Eight MAVLink-level attack scenarios with labels; localhost guard, rate and duration caps, kill switch | ADR-0002 |
| `ml/` | One feature implementation (`common/dronenet_common/features.py`), sliding 1 s window with a 100 ms hop, fast-path rules, calibrated models, TreeSHAP | ADR-0004, ADR-0005, ADR-0009, ADR-0018 |
| `backend/` | REST and `/ws/live`, JWT roles, append-only audit log, approvals and blocks (outbox), settings, rate limits | ADR-0006, ADR-0008, ADR-0014 |
| `backend/agent/` | Alert-triggered investigation and chat copilot; tools, citation checker, guardrails, deterministic fallback | ADR-0007, ADR-0016 |
| `web/` | Live airspace, network graph, alerts with the agent panel, forensics, reports, drone anatomy; a full mock mode | ADR-0011 to ADR-0013, ADR-0015 |
| `common/` | Pydantic models that match `contracts/`, stream helpers, features, the component catalogue | ADR-0001 |

## 3. Data flow

Every Redis stream, who writes it and who reads it. Consumers use consumer groups and are idempotent
(delivery is at least once). Message IDs are the Redis entry IDs in `mav:messages`, and the agent's citations
(`msg:<id>`) and every alert's `evidence_msg_ids` point to them.

```mermaid
flowchart LR
    sensor["sensor"] -- "every decoded frame" --> messages[/"mav:messages<br/>MAXLEN ~1,000,000"/]
    attacks["attacks"] -- "start / end per run" --> labels[/"mav:labels"/]
    messages --> ml["ml inference"]
    messages --> be["backend consumer<br/>(TimescaleDB, /ws/live)"]
    settings[/"mav:settings<br/>full snapshots"/] --> ml
    ml -- "rule and model alerts" --> alerts[/"mav:alerts"/]
    alerts --> be
    be -- "new alert" --> agent["Sentinel agent"]
    agent -- "every step" --> steps[/"agent:steps"/]
    steps --> be
    be -- "after an admin approves" --> control[/"mav:control"/]
    control --> sensor
    be -- "after an admin changes a setting" --> settings
    labels -. "offline" .-> dataset["ml dataset builder<br/>and the e2e harness"]
    be -- "batches every 100 ms" --> ws(["web UI"])
```

The latency budget (detection < 500 ms from the label `start`) and what the e2e run measured:

| Hop | Budget | Measured p95 |
|---|---|---|
| Capture → `mav:messages` | ≤ 20 ms | 0.7 ms |
| Window end → model alert | ≤ 30 ms + next hop | 46 ms |
| Alert → WebSocket client | ≤ 50 ms + 100 ms batch | 98 ms |
| Label start → correct-type alert, worst attack type | < 500 ms | 180 ms |
| Proxy transit of legitimate frames | < 5 ms | 0.5 ms |

## 4. Alert → approval → block

The sequence for one command injection, the attack `make demo` shows. The agent can only ask for a block. The
block's target is taken from the evidence packets the alert cites, never from the LLM's text. Only the
approval endpoint writes `mav:control`, in the same transaction as the decision (transactional outbox,
ADR-0008).

```mermaid
sequenceDiagram
    autonumber
    participant A as Attacker (simulator)
    participant S as Sensor proxy
    participant R as Redis
    participant M as ML inference
    participant B as Backend
    participant G as Sentinel agent
    participant L as LLM provider
    actor H as Admin (web UI)

    A->>S: unsigned COMMAND_LONG, unknown sys_id
    S->>S: forward (fail open), decode
    S->>R: XADD mav:messages
    R->>M: new messages (consumer group)
    M->>M: fast-path rule: unknown sys_id sends a command
    M->>R: XADD mav:alerts (command_injection, evidence IDs)
    R->>B: alert (consumer group)
    B-->>H: /ws/live batch: alert (red packet)
    B->>G: investigate(alert)
    G->>B: tools: get_recent_packets, get_traffic_stats, run_anomaly_model, search_similar_incidents
    G->>L: evidence, wrapped as untrusted data
    L-->>G: analysis with msg:<id> citations
    G->>G: citation and number checker
    G->>B: block_sender(alert) as a request only
    B->>B: target = sender of the evidence packets, approval pending (expires in 15 min)
    G->>R: XADD agent:steps (every step)
    B-->>H: /ws/live: agent steps, approval request
    H->>B: POST /api/approvals/{id}/approve with a reason (admin, four-eyes)
    B->>B: audit_log + block + control row, one transaction
    B->>R: XADD mav:control block_sender (expires in 1 h)
    R->>S: control entry
    S->>S: drop datagrams from the blocked sender
    A->>S: the attack again
    S--xA: dropped (blocked)
```

What the e2e run measured for this path: the `command_injection` rule alerted with p95 2.7 ms; every block
applied within 0.09 s of the approval; 0 of 234 probe frames got through; and 0 of 153,233 legitimate frames were lost.

The agent's own graph (`backend/agent/graph.py`):

```mermaid
stateDiagram-v2
    [*] --> receive_alert
    receive_alert --> gather_evidence
    gather_evidence --> analyze
    analyze --> decide
    decide --> request_approval: block_sender
    decide --> write_report: monitor or dismiss
    request_approval --> write_report
    write_report --> [*]
```

`decide` has the last word in code (`backend/agent/decide.py`). A block needs all of these: an attack type, a
score at or above the threshold, an evidence sender that is not a configured drone or GCS endpoint, and a clean
citation check. A flood also needs a sustained flooder (ADR-0016). On an LLM outage or an exhausted budget, the agent writes a
deterministic report and recommends `monitor` (`backend/agent/fallback.py`).

## 5. Deployment

One laptop runs everything (`docker compose up -d`). Every published port is bound to 127.0.0.1
(`scripts/check_compose.py`, NFR-17). The sensor uses the host network, so it can sit between PX4 SITL and the
GCS, which run on the host. The other services share the `sentinel` bridge network, with the fixed subnet
172.28.0.0/16 that the attack guard allows.

```mermaid
flowchart TB
    subgraph laptop["Developer laptop (127.0.0.1 only)"]
        subgraph host["Host network"]
            px4["PX4 SITL<br/>UDP 14540 / 14580"]
            qgc["QGroundControl<br/>UDP 14550"]
            sensor["sensor container<br/>network_mode: host"]
            attacks["attacks CLI<br/>(local targets only)"]
            webdev["web: Next.js<br/>:3000"]
        end
        subgraph bridge["Docker network sentinel, 172.28.0.0/16"]
            redis[("redis :6379")]
            postgres[("postgres :5432<br/>TimescaleDB + pgvector")]
            minio[("minio :9000 / :9001")]
            mlflow[("mlflow :5000")]
            mlc["ml"]
            backend["backend :8000"]
            ollama["ollama :11434<br/>(profile ollama)"]
        end
    end
    anthropic["Anthropic API<br/>(optional)"]
    vercel["Static hosting<br/>web in mock mode (optional)"]

    px4 <--> sensor
    sensor <--> qgc
    attacks --> sensor
    sensor --> redis
    sensor --> minio
    mlc --> redis
    backend --> redis
    backend --> postgres
    backend --> minio
    backend -.-> ollama
    backend -.-> anthropic
    webdev --> backend
    mlc -.-> mlflow
    webdev -. "same build, mock data" .-> vercel
```

| Port | Service |
|---|---|
| UDP 14540 / 14580 | PX4 SITL MAVLink out (to the sensor) / each drone's own port |
| UDP 14550 | sensor proxy → GCS |
| 6379 | Redis |
| 5432 | PostgreSQL (TimescaleDB + pgvector) |
| 9000 / 9001 | MinIO API / console |
| 5000 | MLflow |
| 8000 | backend (FastAPI) |
| 3000 | web (Next.js) |
| 11434 | Ollama (optional) |

Two more ways to run it, with the same code:

- **Local process stack** (`e2e/e2e/stack.py`): Redis, the sensor, ML and the backend as local processes on a
  throw-away database, with the harness playing the drones and the GCS. `make e2e` and `make demo` use it, and
  so does CI. It needs no Docker and no PX4.
- **Mock-data web UI** (`NEXT_PUBLIC_DATA_SOURCE=mock`): an in-browser mock backend (ADR-0013). It needs no
  services at all, and it is plan C of `docs/demo-fallback.md`.

## Security boundaries

| Boundary | Control |
|---|---|
| Browser → backend | JWT access token (15 min) and a refresh cookie (ADR-0014); roles enforced on every endpoint, deny by default; CORS limited to the web origin; rate limits on auth and chat |
| Agent → system state | tools cannot change state; `block_sender` only creates a pending approval; four-eyes approval by an admin; approvals expire in 15 min and blocks in 1 h |
| Packet data → LLM | payloads, STATUSTEXT strings, logs and notes are wrapped as untrusted data (`backend/agent/untrusted.py`); answers are checked against tool outputs (`backend/agent/checker.py`) |
| Services → Redis | one ACL user per service, each allowed only the streams and commands it needs (`scripts/redis_acl.sh`, NFR-18) |
| Simulator → network | `attacks/attacks/guard.py` resolves every target and refuses anything outside 127.0.0.0/8, ::1 and the compose subnet (`ATTACK_ALLOWED_CIDR`, 172.28.0.0/16) |
| Audit | `audit_log` is append-only; every login, approval, rejection and settings change is recorded with its actor and reason |
