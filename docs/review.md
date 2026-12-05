# Phase 9 — senior code review

Scope: the whole repository at commit `b6dbd31`, the head of `phase-8d-anatomy`. That is about 26k lines:

- sensor 1.3k, attacks 1.4k, ml 3.9k and common 1.4k (Python);
- backend 7k and agent 5.1k (Python);
- web (TypeScript).

The review also covers a dependency audit and a secrets scan. Every `file:line` below refers to that commit.

**Severity scale:**

| Severity | Meaning |
|---|---|
| High | Breaks a safety or security rule in CLAUDE.md, or silently loses data or detection in a normal failure (a Redis restart, a single bad row). |
| Medium | A real weakness that needs a second condition before it hurts, or that weakens a guarantee without breaking it. |
| Low | A hardening gap, an inefficiency or a rough edge with a clear workaround. |

The **Fixed in** column names the Phase 9-1 commit that fixes the finding. Each fix comes with a test. Detection-quality findings (D-1 to D-3) were Phase 9-2 work, on their own branch (`phase-9-detection`), because they needed new training runs and a full e2e rerun. Their **Status** column names the Phase 9-2 commits; the measured effect is in `docs/evaluation.md` ("Phase 9-2: before and after").

## 1. Dependency audit and secrets scan

| Check | Result before | Result after |
|---|---|---|
| `pip-audit` | **37 known advisories** in 4 packages (table below) | **0** |
| `npm audit` (web, prod and dev) | 0 vulnerabilities | 0 vulnerabilities |
| `detect-secrets` on every tracked file¹ | 32 hits in 19 files, **all reviewed as placeholders or test values** (list below) | Same 32, recorded in `.secrets.baseline` as `is_secret: false`; the scan now runs in pre-commit and CI |
| Git history grep for key-shaped strings (`sk-ant-`, `AKIA`, `-----BEGIN`, `ghp_`) | Only the fake `sk-ant-test-0123456789abcdef` in an agent test | Unchanged |

¹ Run without the HexHighEntropy plugin, because the repository holds many hash and ID fixtures. Generated and binary files are excluded: `package-lock.json`, GLB models, `fixtures/` and the OpenAPI JSON.

Python packages with advisories, as pinned at `b6dbd31`:

| Package | Pinned | Advisories | Upgraded to |
|---|---|---|---|
| pyjwt | 2.10.1 (`backend/pyproject.toml:24`) | 22 | 2.15.1 |
| starlette (via fastapi 0.120.4, `backend/pyproject.toml:16`) | 0.49.3 | 10 | 1.10.0, with fastapi 0.165.2 |
| setuptools (build requirement `setuptools>=69` in every `pyproject.toml`) | 79.0.1 | 3 | `>=84.1` |
| pyarrow (`ml/pyproject.toml:18`) | 21.0.0 | 2 | 23.0.1 |

Starlette 1.x is a major version. The whole backend suite passes on it. The only change needed was in `tests/test_permission_matrix.py`: FastAPI 0.165 keeps included routers nested, so the test now flattens them with `iter_route_contexts`.

The 32 secrets-scan hits are:

- the `CHANGE_ME` values in `.env.example`;
- the CI-only Postgres password (`ci.yml`, `e2e.yml`) and `e2e-not-a-secret`;
- the mock-mode demo credentials (`web/src/lib/auth/mock.ts`, documented as public);
- the audit marker `"reset"` in `users.py`;
- fake passwords and keys in tests (`backend/tests/*`, `sensor/tests/test_config_health.py`, `web/e2e/helpers.ts`, `auth.test.ts`);
- the Redis ACL script's variable names.

## 2. Findings by severity

### High

| ID | Area | Finding | Where | Fixed in |
|---|---|---|---|---|
| S-1 | Safety (attacks) | **The localhost guard could be bypassed by DNS rebinding.** `ScenarioRunner.run` resolves the target host and checks each address against the allowed networks. But `UdpSender.send` then sends to the *host name*, which the OS resolves again for every packet. A name that answered `127.0.0.1` at the check and a public address afterwards would receive attack traffic. This breaks CLAUDE.md's hard rule ("resolve the host first; reject anything outside …"). | `attacks/attacks/sender.py:60`, `attacks/attacks/runner.py:94` | `fix(attacks)`: `UdpSender` runs the guard itself and keeps the single checked literal address; the runner refuses a sender pinned elsewhere. Tested with a resolver whose second answer is public: the name is resolved once and every packet goes to `127.0.0.1`. |
| S-2 | Security (dependencies) | **37 known advisories in pinned dependencies** (section 1). pyjwt and starlette are both on the request path of every authenticated call. | `backend/pyproject.toml:16,24`, `ml/pyproject.toml:18`, all `pyproject.toml` build requirements | `fix(deps)`; `pip-audit` is now clean |
| B-1 | Reliability (backend) | **Persistence stopped for good after a Redis restart.** `StreamConsumer.run` created its consumer group once, before the retry loop. Two failure cases follow. If the backend started before Redis, the consumer task died. If Redis restarted without its data, every `XREADGROUP` failed with `NOGROUP`, and the loop retried that forever without recreating the group. Messages, alerts and agent steps were then no longer stored, while `/healthz` stayed green. (The ML service already handled this case.) | `backend/app/consumers.py:70` | `fix(backend)`: the group is (re)created inside the loop. A test flushes Redis mid-run and checks that persistence resumes. |
| B-2 | Reliability (backend) | **One bad row stalled a stream forever.** When the database refused one entry of a batch (a constraint or range error), the whole batch went back to pending and was retried with backoff, forever. Nothing behind it on that stream was ever stored. | `backend/app/consumers.py:84` | `fix(backend)`: after 3 failed tries the batch is written entry by entry. An entry that still fails *while the database answers* is dead-lettered: logged with its stream ID, counted in `backend_stream_entries_dead_lettered_total` and acknowledged. During an outage nothing is dead-lettered; a test covers both cases. The agent's alert trigger (a consumer subclass) starts investigations only for committed alerts. |
| B-3 | Reliability (ML) | **Alerts were lost, and messages counted twice, when publishing failed.** If an `XADD` to `mav:alerts` failed mid-batch, that batch's alerts were gone: their windows were already closed. The pending re-read then fed the same messages to the engine a second time, inflating the next windows' rates. On top of that, an empty pending re-read was treated as "idle" and closed every window on the wall clock. | `ml/ml/service.py:155`, `ml/ml/service.py:249` | `fix(ml)`: unsent alerts are queued (a growing alert replaces its queued copy) and sent first once Redis is back. Entries the engine has already seen are skipped, and only an empty read of *new* entries counts as idle. A test fails Redis at two points and gets exactly the same alerts and message count as a clean run. |

### Medium

| ID | Area | Finding | Where | Fixed in |
|---|---|---|---|---|
| S-3 | Security (auth) | **A revoked session kept its live feed for up to 15 minutes.** `/ws/live` checked only the access token's expiry. After a logout, a refresh-token reuse (which revokes the session as theft) or a user being deactivated, the socket kept streaming traffic, alerts and agent steps until the token ran out. | `backend/app/live.py:172` | `fix(backend)`: logout closes that session's sockets immediately (4401). The hub re-checks every open socket's session every `WS_SESSION_CHECK_S` (10 s), so revoked sessions and inactive users are closed. Tested end to end with uvicorn. |
| S-4 | Safety (attacks) | **`ATTACK_ALLOWED_CIDR` accepted any private range**, including `10.0.0.0/8` and all of `192.168.0.0/16`, where a real drone or GCS can live. CLAUDE.md allows only loopback and the compose subnet. | `attacks/attacks/guard.py:41` | `fix(attacks)`: an extra range must be loopback, or a Docker bridge network (a /16 or smaller inside 172.16.0.0/12, a /20 or smaller inside 192.168.0.0/16). LAN ranges are refused, with tests. |
| S-5 | Security (web) | **No anti-framing or hardening headers.** Any site could frame the admin Approve/Reject screen (clickjacking). There were also no `nosniff`, referrer or permissions headers. | `web/next.config.ts:8` | `fix(web)`: `frame-ancestors 'none'`, `X-Frame-Options: DENY`, `base-uri`/`object-src`/`form-action` limits, `nosniff`, `strict-origin-when-cross-origin` and a permissions policy on every page. Checked by `e2e/security-headers.spec.ts`. |
| S-6 | Security (auth) | **Login was rate-limited per client IP only** (5 per minute). Guesses spread across many addresses were never slowed down. | `backend/app/api/auth.py:126` | `fix(backend)`: failed logins also count per e-mail address, from any IP (`RATE_LIMIT_LOGIN_ACCOUNT_PER_MIN`, default 10). The limit is checked before any password work. An unknown e-mail is limited in the same way, so the 429 does not reveal whether an account exists. |
| B-4 | Reliability (backend) | **The live feed died if Redis was down when the backend started.** `LiveHub._reader` read the stream tails before entering its retry loop, so the first error ended the task, and `/ws/live` delivered nothing until a restart. | `backend/app/live.py:98` | `fix(backend)`: the tails are read inside the retry loop. Tested with a Redis that fails twice and then answers. |
| D-1 | Detection | **`spoofed_sysid` is typed correctly in only 3 of 20 live runs.** `_impersonation_type` reads a byte-identical HEARTBEAT as `replay` and a drone-side one as `telemetry_tampering` (Phase 7). | `ml/ml/rules.py:338` | Fixed in Phase 9-2 (ADR-0017, ADR-0018). Root cause: the e2e harness's normal traffic numbered frames per message type, not per sender, so the drone's sequence numbers jumped back and forth (`fix(attacks)` f238dc3). Also: a repeated HEARTBEAT is no longer replay evidence (`feat(ml)` 0707d06), and training-only continuous-spoofing runs (`feat(ml)` 998b557). |
| D-2 | Detection | **Replay p95 latency to the correct type is 584 ms**, against a 500 ms target. The scenario's first repeat comes 0.5–0.8 s after the label start, and no fast-path rule types a repeated unsigned command. | `ml/ml/rules.py`, `scenarios/replay*.yaml` | Fixed in Phase 9-2 (ADR-0017): fast-path rule (d) `replayed_command` types a repeated command from an outside endpoint at its first repeat (`feat(ml)` 0707d06); the `first_malicious_ts` label point reports latency from the attack's signal as well as from its start (`feat(attacks,e2e)` aa92408). |
| D-3 | Detection and agent | **Floods are never blocked.** The analyst recommends `monitor` for every flooding alert, so a sustained flood from a foreign endpoint keeps running. | `backend/agent/decide.py` | Fixed in Phase 9-2 (ADR-0016, `feat(agent)` c79e21d). Root cause: the agent decided on the alert's first publication (16 evidence packets, under the analyst's 20-packet bar). Now the traffic statistics measure each endpoint's flood, a flooding alert's investigation waits 4 s, and a sustained flood leads to `block_sender` after approval; a short burst stays `monitor`. |

### Low

| ID | Area | Finding | Where | Status |
|---|---|---|---|---|
| S-7 | Security (web) | The CSP has no `script-src` restriction. That would need per-request nonces for Next's inline scripts, which means dynamic rendering for every page. The other headers (S-5) and React's escaping limit the exposure: `dangerouslySetInnerHTML` and `eval` appear nowhere in `web/src`. | `web/next.config.ts` | Residual risk, accepted for the demo |
| S-8 | Security (process) | The only secrets check was `detect-private-key`; an API key or password committed by mistake would not be caught. | `.pre-commit-config.yaml:13` | `ci:` detect-secrets with a reviewed baseline, in pre-commit and CI |
| S-9 | Security (Redis) | Consumer-group commands need read-write key access, so `ml` and `backend` could `XACK` another service's group (ADR-0008 residual). | `scripts/redis_acl.sh` | Accepted (ADR-0008) |
| P-1 | Performance (ML) | Alerts are sent with one `XADD` round trip each instead of a pipeline. This is harmless at current alert rates: dedup and updates (ADR-0004) keep the count small. | `ml/ml/service.py:157` | Open; pipeline it if alert volume grows |
| P-2 | Performance (sensor) | The control consumer reads `mav:control` from `0-0` on every start. It replays up to the stream's 100k-entry cap; expired entries are dropped as they are read, so this only affects start-up time. | `sensor/sensor/control.py:164` | Open; could start from now − 1 h, because no block outlives that by default |
| P-3 | Scalability (backend) | Rate-limit counters and the WebSocket hub live in one backend process. Compose runs one process; running several would need Redis behind `RateLimiter.hit`. | `backend/app/ratelimit.py:47` | Documented in the module |
| R-1 | Reliability (backend) | If `mav:control`'s `XADD` succeeds but the following commit fails, the same control is published twice. The sensor applies the same block twice idempotently (same match, same expiry), so this is harmless. | `backend/app/approvals.py:667` | Accepted |
| U-1 | UX (auth) | ~~E-mail addresses are compared case-sensitively at login and stored as typed when a user is created, so `Admin@…` cannot sign in as `admin@…`.~~ | `backend/app/api/auth.py:133`, `backend/app/api/users.py:36` | **Not a defect** (rechecked in Phase 9-2). The `Email` type (`backend/app/api/schemas.py:22`, since Phase 4) trims and lower-cases every address the login, the users API, the CLI and the bootstrap admin accept, so stored rows are lower-case and login ignores case. Tests: `test_email_is_case_insensitive`, `test_create_user_hashes_and_audits` (a duplicate that differs only in case gets 409), `test_create_user_reads_the_password_from_the_environment`. This review misread `auth.py:133`; no migration is needed |
| U-2 | UX (anatomy) | The ghost drone asks for at most 500 GPS fixes. At 10 Hz over the 12 s window that covers 4 drones, but a denser recording would be cut without saying so. | `web/src/components/anatomy/GhostDrone.tsx:28` | **Fixed** (Phase 9-2, branch `phase-9-ux-fixes`): the fixes are paged with the API cursor (`web/src/lib/api/pages.ts`, unit-tested) up to 5,000, and a visible note says when the window holds more |
| U-3 | UX (demo) | "Run demo" cannot reach the sensor under compose: the backend is on the bridge network while the sensor uses host networking. `DEMO_MODE` stays `false` in compose (ADR-0015). | `docker-compose.yml` | Phase 10 |

### Checked and found sound

These areas were reviewed and showed no defect:

- **Auth:** argon2 with a dummy hash for unknown users; JWT pinned to one algorithm; the role read from the database on every request; refresh rotation with reuse detection; the cookie refresh restricted to the web origin.
- **Authorization:** deny-by-default routers, guarded by the permission-matrix test.
- **Approvals:** `SELECT … FOR UPDATE` on the alert and the approval; the block target derived only from stored evidence packets, never from LLM text; protected drone and GCS endpoints refused; an outbox published in sequence order under an advisory lock.
- **Demo runner:** admin-only and `DEMO_MODE`-only; catalogue scenarios only; paths confined to `scenarios/`; an allow-listed child environment; audited.
- **Agent:** deterministic `decide` guardrails; step and token budgets; untrusted-data wrapping.
- **API inputs:** every list endpoint has a capped `limit`, and time ranges are bounded.
- **Sensor:** fails open on Redis errors; the publish queue is bounded.
- **Web data handling:** tokens kept out of storage in live mode; the WebSocket token sent in the subprotocol, not the URL.

## 3. Test and lint results after the fixes

The results are recorded in `docs/progress.md`, section "Phase 9-1".
