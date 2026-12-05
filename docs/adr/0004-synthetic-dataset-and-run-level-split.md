# ADR-0004: Synthetic training data, run-level split, decision policy and alert updates

- Status: Accepted (2026-12-03, approved with the Phase 3c plan: dataset source "synthetic, from the 3b
  generators"; models "baseline + Isolation Forest + XGBoost")
- Context: Phase 3c needs labelled traffic to train and evaluate on. The development container has no PX4,
  QGroundControl or Docker, and the project's tests must never need them (CLAUDE.md, Testing strategy). The
  model must be evaluated in a way that would survive an examiner asking "is this just memorising the test set?".

## Decision

### 1. Data: a synthetic harness built from the Phase 3b generators
`scripts/make_labelled_dataset.py` simulates the proxied system — 3 drones with physically consistent
telemetry (circle/hover missions, boot clock, battery), a GCS with realistic episodes (parameter downloads,
mission uploads, mode/arm commands, parameter writes, GCS restarts with a new sequence counter) and benign
read-only monitoring tools on unknown ports (hard negatives) — and plays the **same** attack generators and seeds
the live runner (`python -m attacks run`) uses. Each frame is decoded by the sensor's own decoder
(`sensor.decode.Decoder`), so `mav:messages` entries are byte-for-byte what the proxy would publish, and labels
are the `mav:labels` entries the runner would write. The output (`messages.jsonl.gz`, `labels.jsonl`,
`manifest.json` with `"synthetic": true`) has the same shape as a Redis recording, so on the developer machine the
same pipeline runs on real SITL data with `python -m ml build-dataset --redis-url ...`.

Every artefact derived from synthetic data says so: the dataset card, the bundle metadata (`synthetic: true`),
the MLflow run tag `synthetic_data`, `docs/evaluation.md` and the inference service's start-up log.

Dataset size (meets requirements §9 minimums): 5 seeds x 3 parameter sets x 8 attack types = 120 attack runs
(15 per type), 84 normal sessions of 180 s on 3 drones = 12.6 drone-hours of normal flight; held out: seeds 4 and
5 (40 % of the runs of every type) and the latest 25 % of normal stretches (~3 drone-hours).

### 2. Labelling (FR-15)
A 1 s window (100 ms hop) of a drone's link carries an attack class only if it contains at least one packet from
that attack's endpoint during its labelled interval (± 0.5 s clock skew); otherwise it is `normal`, including
the windows of an attack run before the first attack packet and after the last one.

### 3. Split (FR-17)
Whole groups (one attack run, or one stretch of normal flight) go to exactly one of fit / calibration / test:
held-out **seeds** for attack runs (the highest 30 % of seeds, ≥ 1), the **latest** 25 % of normal stretches by
time; calibration = one run per attack type + the latest 20 % of the remaining normal stretches. Windows whose
1 s span reaches into the previous group are purged. A random row split is detected as leakage by a test
(`assert_no_leakage`). The generalisation experiment holds out a whole parameter set; the unseen-type experiment
removes one attack type from training.

### 4. Decision policy and thresholds
One function (`ml.bundle.decide`) is used by the evaluation and the service: alert if the calibrated XGBoost
attack probability `1 − P(normal)` reaches its threshold, else if the Isolation Forest anomaly score reaches its
threshold. Thresholds are chosen on the calibration split (lowest threshold with ≤ 1 in 10,000 calibration
normal windows above it), stored in the bundle as recommendations, and overridden by `ML_XGB_THRESHOLD` /
`ML_IFOREST_THRESHOLD` (Phase 6: admin settings).

### 5. Alert updates (FR-25)
One open alert per (drone, attack type, attacker endpoint). A repeat within 10 s of the last hit adds evidence and
is **re-published with the same `alert_id`** at most every 2 s; after 10 s of silence the next hit opens a new
alert. `alert_id` is a UUIDv5 of the key and the first evidence message ID, so re-processing stream entries after
a restart reproduces the same IDs. **Consumers (Phase 4 backend) must upsert alerts by `alert_id`** — the alert
contract is unchanged (`schema_version` 1).

## Consequences
- The models, split, metrics and service are exercised end to end without PX4, and the evaluation is
  reproducible from a seed (`make -C ml pipeline`).
- Synthetic traffic is cleaner than real SITL traffic. The numbers in `docs/evaluation.md` show the pipeline
  works and how the methods compare; they are not a claim about real flights. Phase 7 repeats the evaluation on
  recorded SITL traffic, and the harness is the first thing to revisit if real-data results differ.
- Known gap: the generators were written by the same author as the detector, so the attacks may be easier to
  separate than an independent red team's would be. The leave-one-type-out experiment partly measures this.
