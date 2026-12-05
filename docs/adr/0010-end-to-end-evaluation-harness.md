# ADR-0010: End-to-end evaluation harness (`make e2e`)

- Status: Accepted (2026-12-04). The project owner chose the options below when Phase 7 was planned
  (branch `phase-7-testing`).
- Context: Phase 7 must show, on the whole running system, the numbers the earlier phases measured
  in isolation:
  - detection latency per attack type, from the label `start` to the alert (NFR-1, M-5);
  - false alarms per hour of normal flight (M-4);
  - an approved block is enforced quickly (M-7) and never drops legitimate traffic (M-8);
  - nothing reaches the proxy without a human (M-12);
  - every agent report passes the checker (M-10);
  - restarts lose nothing and duplicate nothing (NFR-10);
  - WebSocket fan-out under load, with a slow client (NFR-7);
  - the ML results can be reproduced (FR-62, NFR-32, M-16).

  Several questions had no answer in CLAUDE.md:
  - where the harness lives;
  - which analyst investigates the alerts (a live LLM costs money for every alert, and the run must
    work offline);
  - how long a run takes;
  - how it runs where there is no Docker.

## Decision
1. **A top-level `e2e/` package** (`dronenet-e2e`), not a folder inside one service. It drives all
   of them and imports the attack simulator, which no single service should depend on. It has the
   usual `make lint` / `make test` / `make fmt` targets and is part of the root `make lint test`.
2. **The harness plays PX4 and the GCS.** It sends the synthetic normal-flight traffic
   (`attacks.normal`, the same generator as the training data) from each drone's real port and
   from the GCS port, and receives what the proxy forwards on the same sockets. So it measures,
   for every legitimate frame, whether it arrived (M-8) and its proxy transit time. Attacks are
   sent by the simulator's own `ScenarioRunner`, with its localhost guard, rate and duration caps
   and its `end` label in a `finally`. The harness never builds attack packets itself.
3. **Each attack run uses a new attacker UDP port.** An alert is attributed to a run only when its
   evidence contains a message from that port, published between the run's label `start` and its
   `end` plus the quiet gap. The alert's own `attack_type` is never trusted for attribution. Alerts
   that match no attacker are counted as alarms on legitimate traffic.
4. **Latency is measured on one host's wall clock:**
   - label `start` (written just before the first attack packet) to the alert's entry on
     `mav:alerts`, using the Redis entry-ID time;
   - the WebSocket arrival at a monitoring client.

   Reported per attack type:
   - first alert of any type (the fast path);
   - first alert of the run's own type: the NFR-1 / M-5 verdict;
   - first *model* alert;
   - WebSocket arrival.

   NFR-1 says "ML path". Here that means the path through the ML inference service, which runs
   both the fast-path rules and the models. The model-only numbers are shown next to it and are
   not hidden.
5. **The analyst is the offline reference provider** (`LLM_PROVIDER=reference`, added in this
   phase). It replays the reference analysis the agent eval set scores at 100 %, through the real
   graph, tools, checker and guardrails, at no cost and with no network.
   - `make e2e E2E_LLM=live` runs a **sample** with the Anthropic API instead:
     - one run per attack type, no normal flight and no load phase;
     - the key is taken from the environment only and is never written anywhere;
     - the results go to JSON. The sample does not replace the report section.
   - M-11 (report quality) is scored by the supervisor separately. The reference analyst says
     nothing about it.
6. **Two sizes:**

   | Target | Runs per type | Normal flight | Load | ML reproduction | Wall time |
   |---|---|---|---|---|---|
   | `make e2e` | 20 | 10 min | 30 s | yes | about 40 min (measured: 37.6) |
   | `make e2e-quick` | 3 | 2 min | 10 s | no | about 8 min (measured: 7.5) |

   CI runs the quick size nightly and on demand (`.github/workflows/e2e.yml`), not on every push.
   It uses a small model trained from `fixtures/synth_mini`, because models are never committed.
7. **Two stack drivers:**
   - `E2E_TARGET=local` (default) starts every service as a local process. It uses `redis-server`
     with the ACL file from `scripts/redis_acl.sh` and AOF, and a throw-away database
     `sentinel_e2e_<hex>` on the PostgreSQL server in `E2E_DATABASE_URL`, dropped afterwards unless
     `E2E_KEEP=true`. The local stack runs without PCAPs (no MinIO) and with
     `DB_TIMESCALE=optional`.
   - `E2E_TARGET=compose` uses `docker compose` on the developer machine.

   The cloud container and CI have no Docker daemon, so only the local driver has been exercised
   there.
8. **ML reproduction is a step of the full run:**
   - the ML service's own `make data dataset train evaluate` runs into the run's work directory;
   - it passes when the dataset hash is identical and the macro-F1 of XGBoost and of the deployed
     policy are both within ±0.01 of the committed `models/current/evaluation.json`;
   - the committed model and report are never overwritten.

   `ml/Makefile` takes `REPORT`, `FIGURES` and `CARD` for this.
9. **Outputs:**
   - `e2e/results/<run_id>.json`, which is committed;
   - a generated section of `docs/evaluation.md` between `<!-- e2e:begin -->` and
     `<!-- e2e:end -->`, citing the run ID and commit (FR-62);
   - the latency figure `docs/img/eval/e2e_latency.png`.

   `ml evaluate` keeps that section when it rewrites the file (`ml.report.preserve_blocks`), and
   now also draws per-class ROC curves (`roc_xgb.png`). Exit codes:
   - 0: every measured target is met;
   - 1: a target is not met;
   - 2: the run could not be carried out.

## Consequences
- **One command reproduces the system-level evidence for the report and the viva.** Every verdict
  in the generated section has the measured number next to it. A target that could not be measured
  is shown as `n/a`, never as met.
- **The approval flow is exercised for real.** An admin approves the agent's request through the
  REST API. The harness then re-sends the attack from the blocked endpoint and counts what still
  arrives. Every `mav:control` entry is checked against an approved, audited approval in the
  database.
- **Synthetic traffic stands in for PX4 SITL.** The numbers describe the pipeline, not PX4's own
  timing. On the developer machine the same harness runs with `E2E_TARGET=compose`. The
  normal-flight stand-in then still comes from the harness, because SITL's own traffic is not
  labelled frame by frame.
- **Everything runs on one host.** The hops share one clock, which makes cross-service latency
  exact, and one CPU, which makes it pessimistic under load.
- **A full run takes about 40 minutes.** That is why CI runs the quick size, whose p95/p99 rest on
  3 samples per type. The full run is the one cited in the report.
