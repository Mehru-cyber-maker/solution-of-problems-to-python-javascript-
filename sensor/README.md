# Sensor — inline MAVLink UDP proxy

**Status:** implemented (Phase 3a). Design and port map: [`docs/adr/0003-sensor-proxy-design.md`](../docs/adr/0003-sensor-proxy-design.md).

## Purpose
Sits inline between the PX4 SITL drones and the ground station. For every datagram it:
1. forwards it (drone → GCS or GCS → drone) unless an approved block matches its sender;
2. decodes every MAVLink frame (pymavlink), validates it against `contracts/mav_message.schema.json` and
   publishes it to Redis stream `mav:messages` with `drone_id` = the link it travelled on;
3. records it in a rolling PCAP (60 s / 50 MB) that is uploaded to MinIO with time-range metadata.

Blocks come from `mav:control` (written by the backend only after an admin approves). Forwarding never waits on
Redis or MinIO: if either is down the proxy **fails open** and counts what it could not publish.

```
PX4 i  :14580+i ◄──────► :14540+i [drone side]  SENSOR  [GCS side] :14560+i ◄──────► :14550 GCS
                                        │ mav:messages ▲ mav:control
                                        ▼              │
                                      Redis          Redis           PCAPs ─► MinIO
```
Drone `i` (0, 1, 2) has `sys_id` = `drone_id` = `i + 1`.

## Run with PX4 SITL (developer machine)
Not verifiable in the cloud container (no PX4, no Docker daemon). Steps 2 and 3 are the ones to check first.

1. **Infra:** `cp .env.example .env` (set the CHANGE_ME values), then `make up`.
2. **Three PX4 instances** (PX4 multi-vehicle Gazebo docs), one terminal each, from `PX4-Autopilot/`:
   ```bash
   make px4_sitl                                   # build once
   PX4_SYS_AUTOSTART=4001 PX4_SIM_MODEL=gz_x500 ./build/px4_sitl_default/bin/px4 -i 0
   PX4_GZ_STANDALONE=1 PX4_SYS_AUTOSTART=4001 PX4_GZ_MODEL_POSE="0,2" PX4_SIM_MODEL=gz_x500 ./build/px4_sitl_default/bin/px4 -i 1
   PX4_GZ_STANDALONE=1 PX4_SYS_AUTOSTART=4001 PX4_GZ_MODEL_POSE="0,4" PX4_SIM_MODEL=gz_x500 ./build/px4_sitl_default/bin/px4 -i 2
   ```
   Headless alternative for weak laptops: `PX4_SIM_MODEL=none_iris` (see PROMPTS.md Phase 0).
   Each instance `i` gets `MAV_SYS_ID = i + 1` and an onboard MAVLink link: listens on `14580+i`, sends to
   `14540+i` — exactly where the proxy listens.
3. **Stop PX4's direct GCS link**, or the GCS will also talk to the drones around the proxy. In each
   instance's `pxh>` shell:
   ```
   mavlink stop -u 18570      # instance 0; use 18571 for -i 1, 18572 for -i 2
   ```
   Check with `mavlink status`: only the link on `14580+i` should remain.
4. **Sensor:** `.venv/bin/python -m sensor` (or `docker compose --profile sensor up -d` on Linux).
   Check `curl -s 127.0.0.1:9101/readyz` → `{"ready": true, ...}`.
5. **GCS:** start QGroundControl (listens on UDP 14550; it sees 3 vehicles), or fly all three from a script:
   ```bash
   .venv/bin/python scripts/gcs_fly.py --drones 3 --hover 20    # arm, take off, hover, land
   ```
6. **Record a normal-flight fixture** while step 5 runs:
   ```bash
   .venv/bin/python scripts/record_fixture.py --seconds 60 --out fixtures/sitl_normal_3drones.jsonl
   ```

**UDP buffers.** Linux caps `SO_RCVBUF` at `net.core.rmem_max`. The proxy asks for 4 MiB and logs a warning if it
got less. Raise the limit with `sudo sysctl -w net.core.rmem_max=8388608` (persist it in `/etc/sysctl.d/`).

**Attack injection (Phase 3b).** The simulator sends to `127.0.0.1:14540+i` to pose as a drone (reaches the
GCS) or to `127.0.0.1:14560+i` to pose as a GCS (reaches drone `i`). Each attacker socket has its own source
port, which is what an approved `block_sender` matches (with the `sys_id`).

## Configuration
All settings are environment variables; every one is listed with its default in [`.env.example`](../.env.example)
(section "Sensor"). The most important:

| Variable | Default | Meaning |
|---|---|---|
| `SENSOR_DRONES` | 3 | number of drone links (1–32) |
| `SENSOR_LISTEN_BASE_PORT` / `SENSOR_GCS_SIDE_BASE_PORT` / `SENSOR_DRONE_BASE_PORT` | 14540 / 14560 / 14580 | port map (ADR-0003) |
| `SENSOR_GCS_PORT` | 14550 | where the GCS listens |
| `SENSOR_GCS_SYS_IDS` | 255 | sys_ids of the real GCS (feature extraction) |
| `REDIS_URL` | `redis://localhost:6379/0` | streams; against the compose Redis connect as the `sensor` ACL user: `redis://sensor:<REDIS_SENSOR_PASSWORD>@…` (NFR-18). Without it Redis answers NOAUTH: the proxy keeps forwarding (fail-open) but publishes nothing |
| `MINIO_*` | — | PCAP upload; upload is disabled when `MINIO_ROOT_USER` is empty |
| `SENSOR_PCAP_ENABLED` | true | rolling PCAPs |

## Health and metrics
`http://127.0.0.1:9101/healthz` (process up), `/readyz` (proxy bound and Redis reachable; 503 otherwise). "Reachable" is the outcome of the latest
Redis operation: the `mav:control` read (about once a second, so no traffic is needed) or a publish.
`/metrics` (Prometheus text): `sensor_forwarded_total`, `sensor_blocked_total`, `sensor_published_total`,
`sensor_publish_dropped_total`, `sensor_decode_bad_total`, `sensor_pcap_*`, `sensor_control_*`,
`sensor_redis_up`, and latency summaries `sensor_forward_latency_ms` / `sensor_publish_latency_ms`.
Logs are JSON lines (`service: sensor`); every block, unblock and drop is logged with `control_id` and `approval_id`.

## Test, lint, benchmark
```bash
make -C sensor test PYTHON=$PWD/.venv/bin/python     # unit + integration (real redis-server if installed)
make -C sensor lint PYTHON=$PWD/.venv/bin/python
make -C sensor bench PYTHON=$PWD/.venv/bin/python    # NFR-3 latency + NFR-6 throughput (needs redis-server)
make -C sensor bench PYTHON=$PWD/.venv/bin/python BENCH_LOAD_S=600   # full 10-minute NFR-6 run
```
Tests never need PX4, Docker or the network: they use `fixtures/`, loopback UDP and fake/real local Redis.
Integration tests skip when `redis-server` is not installed. Benchmarks write `bench_results/*.json`.

## Dependencies
`dronenet_common` (from `../common`) is installed next to this package, not declared as a pip dependency, so pip
can never resolve it from PyPI (dependency-confusion guard, ADR-0001). Runtime: pymavlink, scapy, redis, minio.
