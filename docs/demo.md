# Demo runbook: detect, explain, approve, block (Phase 6)

What this shows: an unknown sender injects a force-disarm command into a simulated drone. Then:
1. Sentinel's fast-path rule raises an alert in milliseconds.
2. The agent investigates and asks for a block, citing the attacker's packets.
3. Nothing is blocked yet. A human decides.
4. An admin approves, and the sensor drops the attacker's packets within a second. The drone and
   the GCS keep talking.

Every step is recorded in the audit log. Phase 8 adds the web UI, and the same steps then become
buttons. Until then this runbook uses the API.

Everything runs on one machine and targets only the local PX4 SITL simulation (CLAUDE.md,
"Safety and scope").

## Option A: no PX4, no Docker (2 minutes)
The acceptance tests run the real sensor, ML service and backend in one process, with fake
PX4, GCS and attacker peers on loopback. They print the timeline:
```bash
cd backend
TEST_DATABASE_URL=postgresql+asyncpg://postgres@127.0.0.1:5432/postgres \
  ../.venv/bin/python -m pytest -s -o addopts="" \
  tests/integration/test_full_loop.py tests/integration/test_block_flow.py
```
Example output (this machine, 2026-12-04):
```
full loop (ms after the first event)
        0.0  attack: COMMAND_LONG (force disarm) from sys_id 42
        8.4  alert in mav:alerts: command_injection score 1.00 (rule-unknown_sysid_command)
      456.2  agent requested block_sender (agent)
      558.6  admin approves
      591.4  block_sender in mav:control
      599.6  sensor drops the attacker
```

## Option B: the full local stack
### 1. Configure (once)
```bash
cp .env.example .env
# Set every CHANGE_ME:
# - POSTGRES_PASSWORD, MINIO_ROOT_PASSWORD, JWT_SECRET (32+ chars)
# - BOOTSTRAP_ADMIN_PASSWORD
# - one Redis password per service. Each must be 16+ URL-safe characters, and all must differ:
for u in ADMIN SENSOR ML BACKEND ATTACKS; do echo "REDIS_${u}_PASSWORD=$(openssl rand -hex 24)"; done
make -C ml data dataset train PYTHON=$PWD/.venv/bin/python     # a model bundle in ./models/current
```

### 2. Start
```bash
docker compose up -d                                   # postgres, redis (ACL users), minio, mlflow, backend
docker compose --profile sensor --profile ml up -d     # inline proxy + inference service
cd PX4-Autopilot && make px4_sitl gz_x500              # drone 1 (another terminal)
.venv/bin/python scripts/gcs_fly.py                    # or QGroundControl on UDP 14550
```
Four-eyes is on, so you need a second admin to approve the first admin's requests. An analyst can
request blocks:
```bash
docker compose exec backend python -m app create-user --email admin2@example.com --role admin
docker compose exec backend python -m app create-user --email analyst@example.com --role analyst
```
Log in. Access tokens live 15 minutes:
```bash
login() { curl -s localhost:8000/api/auth/login -H 'content-type: application/json' \
  -d "{\"email\":\"$1\",\"password\":\"$2\"}" | python3 -c 'import json,sys;print(json.load(sys.stdin)["access_token"])'; }
ADMIN2=$(login admin2@example.com '<password>')
H="Authorization: Bearer $ADMIN2"
```

### 3. Attack (local SITL only)
The simulator connects to Redis as its own ACL user, which may only write `mav:labels`:
```bash
REDIS_URL="redis://attacks:$(grep ^REDIS_ATTACKS_PASSWORD .env | cut -d= -f2)@localhost:6379/0" \
  .venv/bin/python -m attacks run scenarios/command_injection.yaml
```

### 4. Watch detection and the investigation
```bash
curl -s -H "$H" 'localhost:8000/api/alerts?attack_type=command_injection' | python3 -m json.tool | head -40
curl -s -H "$H" 'localhost:8000/api/agent/runs?mode=investigation' | python3 -m json.tool | head -30
curl -s -H "$H" 'localhost:8000/api/approvals?status=pending' | python3 -m json.tool
```
The pending approval shows:
- `target`: the attacker's IP, port and sys_id, taken from the evidence packets;
- `evidence_msg_ids`;
- `requested_by`: `agent:<run_id>`.

The attacker is still forwarded at this point.

### 5. Decide
```bash
APPROVAL=<id from step 4>
curl -s -H "$H" -H 'content-type: application/json' localhost:8000/api/approvals/$APPROVAL/approve \
  -d '{"reason":"forged disarm from an unknown sender; agent evidence checked"}' | python3 -m json.tool
curl -s 127.0.0.1:9101/metrics | grep sensor_blocked_total     # rises while the attacker keeps sending
curl -s -H "$H" 'localhost:8000/api/blocks?status=active' | python3 -m json.tool
```
Other decisions you can show:
- **Reject:** `POST /api/approvals/{id}/reject` with `{"reason": ..., "alert_status": "dismissed"}`.
- **Unblock:** `POST /api/blocks/{id}/unblock`. Forwarding resumes within 1 s.
- **Renew:** `POST /api/blocks/{id}/renew`, optionally with `{"minutes": 120}`.

All three need a reason.

### 6. Tune detection live
```bash
curl -s -X PATCH -H "$H" -H 'content-type: application/json' localhost:8000/api/settings \
  -d '{"values":{"detection.threshold.replay":0.8},"reason":"fewer replay false alarms in the demo"}'
curl -s 127.0.0.1:9102/readyz        # settings_id changes within ML_SETTINGS_POLL_S (0.5 s)
curl -s 127.0.0.1:9102/metrics | grep ml_attack_threshold
```

### 7. Show the record
```bash
curl -s -H "$H" 'localhost:8000/api/audit?limit=20' | python3 -m json.tool
```
Expected entries: `approval.request` (by the agent run), `approval.approve` (actor, reason),
`block.unblock` and `settings.change` (old and new value).

## Things to point out in the viva
- **The proxy can enforce; a passive sniffer cannot.** Blocks match on the exact
  (IP, port, sys_id). The GCS and the drones can never be blocked (FR-6).
- **The agent recommends; code and a human decide.**
  - The agent has no tool that approves, unblocks or changes settings.
  - The block target comes from captured packets, never from model text.
- **Four-eyes:** the admin who asked cannot approve their own request.
- **Fail-safe defaults:**
  - Blocks expire on the sensor's clock, so a backend outage never extends a block.
  - Redis down delays a block, but never loses or reorders it.
  - The proxy fails open, so a monitoring outage never grounds a drone.
- **Least privilege on the message bus.** Only the backend can write `mav:control`, and only the
  sensor can write `mav:messages` (`backend/tests/integration/test_redis_acl.py`).
