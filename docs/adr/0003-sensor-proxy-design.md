# ADR-0003: Sensor proxy design, port map and the `drone_id` field

- Status: Accepted (2026-12-03, approved with the Phase 3a plan)
- Context: Phase 3a builds the inline MAVLink UDP proxy for **3 simulated drones** (requirements §2). A proxy
  that serves several drones must know which drone's link carried a frame (an attacker can put any `sys_id` in
  a frame), must never stall forwarding (NFR-3, NFR-6, NFR-9), and must fit PX4 SITL's fixed UDP port scheme.

## Decision

### 1. `drone_id` in `mav:messages` (contract amendment, still `schema_version: 1`)
Every `mav:messages` entry carries a required `drone_id` (1–255): the `sys_id` of the drone whose proxied link
carried the frame. It is set by the proxy from the socket the datagram arrived on, never from frame contents, so
a spoofed `sys_id` (attack type `spoofed_sysid`) is still attributed to the link it travelled on. Features are
computed per `drone_id`. No consumer of `mav:messages` exists yet, so this is added to version 1 without a bump;
any later breaking change bumps the version.

### 2. Port map (one socket pair per drone, `i` = 0, 1, 2; drone `sys_id` = `i + 1`)
| Socket | Port | Talks to |
|---|---|---|
| PX4 instance `i` MAVLink (onboard link, PX4 default) | listens `14580+i`, sends to `14540+i` | proxy drone side |
| proxy **drone side** | listens `14540+i` | receives from PX4 `i`; forwards to the GCS from the GCS side socket |
| proxy **GCS side** | listens `14560+i` | sends to the GCS at `14550`; the GCS replies here; forwarded to PX4 at `14580+i` |
| GCS (QGroundControl / `scripts/gcs_fly.py`) | `14550` | sees one endpoint per drone (`14560+i`) |

PX4's own GCS link (local `18570+i` → `14550`) **must be stopped** (`mavlink stop -u 18570+i`), otherwise the
GCS also talks to the drones directly, around the proxy. This wiring is to be verified on the developer machine
(see `sensor/README.md`). All ports are env-configurable (`SENSOR_*_BASE_PORT`).

The attack simulator (Phase 3b) injects **as a GCS** by sending to the drone side's peer socket (`14560+i`,
reaches the drone) or **as a drone** by sending to `14540+i` (reaches the GCS). Its packets therefore have their
own source endpoint, which is what `block_sender` matches on.

### 3. Hot path and fail-open
The datagram callback does only: header-only block check (only when a block exists), `sendto`, counters, and a
non-blocking hand-off to two bounded queues (publisher, PCAP). Decoding, contract validation, JSON encoding and
Redis I/O run in a separate task (batched, yielding every 50 messages); PCAP writing runs in a worker thread.
When a queue is full, or Redis is down, publishing drops and counts (`publish_dropped_total`) — forwarding never
waits. Redis reconnects use a backoff capped at 2 s so publishing resumes ≤ 5 s after recovery (NFR-9).
Proxy sockets request a 4 MiB `SO_RCVBUF` so short loop stalls (GC, scheduler) do not drop datagrams.

### 4. Blocks
`mav:control` is read with plain `XREAD` from `0-0` (not a consumer group): every sensor needs every entry, and a
restarted sensor rebuilds the blocklist from history; expired blocks are ignored. A block matches when the
datagram's source `(ip, port)` equals the block's **and** a frame in it carries the block's `sys_id`.
Protected endpoints (the GCS and every drone) are never blocked (FR-6) — a bad approval cannot ground a drone.
**Blocked packets are neither forwarded nor published**: the drop is logged (first drop WARNING, then a 1 s
summary) and counted (`blocked_total`); the alert that led to the block already holds the evidence.

### 5. Time
`ts` = wall-clock time anchored once at start-up plus monotonic elapsed time (`AnchoredClock`), so NTP steps
cannot make capture times jump backwards inside a run; latencies use the monotonic clock only.

### 6. PCAP
Forwarded datagrams are written as IPv4/IPv6 + UDP packets (link type RAW) with their real endpoints and capture
time. Headers are packed with `struct` (valid checksums) and written with Scapy's `RawPcapWriter`; building a
Scapy packet object per datagram (~300 µs of GIL time each) stalled the event loop and lost packets at 3× load.
Files rotate every 60 s or 50 MB, are uploaded to MinIO with time-range/sha256 metadata, and stay in a capped
local spool (20 files) when MinIO is down.

## Consequences
- ml/ and backend/ group traffic by `drone_id`; contract tests include it; `CLAUDE.md` shows it.
- Measured on the dev container (`sensor/bench_results/`): proxy adds p50 ≈ 0.1 ms, p99 ≈ 0.3 ms at design load;
  2,250 msg/s with 0 forwarding loss and every message published.
- PX4 multi-instance start and the `mavlink stop` step become part of the run instructions and `scripts/demo.sh`.
- A sensor outage stops the link (it is inline). Mitigation for the demo: the sensor is a single small process
  with health checks; Phase 9 may add a "bypass" runbook (point PX4 straight at the GCS).
