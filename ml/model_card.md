# Model card — Sentinel window classifier and anomaly detector

Kept by hand; the numbers come from [`docs/evaluation.md`](../docs/evaluation.md) (generated) and the bundle's
`metadata.json`. Decisions: [ADR-0004](../docs/adr/0004-synthetic-dataset-and-run-level-split.md),
[ADR-0005](../docs/adr/0005-features-v2-and-builtin-treeshap.md).

## Overview
| | |
|---|---|
| Task | Per drone link, every 100 ms: is the last 1 s of MAVLink traffic normal, and if not, which of 8 attack types? |
| Models | **XGBoost** multi-class classifier (9 classes), sigmoid-calibrated · **Isolation Forest** trained on normal windows only |
| Decision | alert if calibrated `1 − P(normal)` ≥ XGBoost threshold (type = most likely attack); else if anomaly score ≥ IsoForest threshold (type = classifier's most likely attack) — `ml.bundle.decide` |
| Inputs | 21 window features (`dronenet_common.features`, version 2): rate, size and timing statistics, sequence anomalies, sender novelty (unknown sys_id / endpoint, endpoints per sys_id), command / parameter-write / mission-write counts, duplicate frames, `time_boot_ms` regressions, GPS physics (implied speed, acceleration, velocity residual) |
| Outputs | alert with `attack_type`, `score`, evidence message IDs, top 5 SHAP features, `affected_components`, `model_version` |
| Version | `xgb-<date>-<hash4>` / `iforest-<date>-<hash4>`, hash over dataset hash + parameters; MLflow registry `sentinel-classifier`, alias `serving` |
| Owner / use | DroneNet Sentinel final-year project; decision support for a human analyst. **Never blocks anything by itself** — blocks need an approved, human-reviewed action (CLAUDE.md agent rules). |

## Training data
Synthetic (ADR-0004): `scripts/make_labelled_dataset.py` plays the Phase 3b attack generators against a simulated
3-drone system and decodes every frame with the sensor's own decoder. 120 attack runs (8 types × 3 parameter
sets × 5 seeds), 12.6 drone-hours of normal flight with realistic GCS activity (parameter downloads, mission
uploads, mode/arm commands, parameter writes, GCS restarts) and benign read-only monitoring tools on unknown
ports. Windows are labelled by time interval **and** attacker endpoint. Full card: `docs/dataset_card.md`.

## Training procedure
- Split by **run** and time (never by row): test = seeds 4–5 (40 % of the runs of every type) + the latest 25 %
  of normal flight; calibration = one run per type + the latest 20 % of the remaining normal flight; windows that
  straddle two groups are purged. A random row split is rejected by `assert_no_leakage`.
- XGBoost: 300 trees, depth 6, learning rate 0.1, subsample / colsample 0.8, `hist`, balanced sample weights
  (`n / (k · n_c)`) against the ~97 % normal class, seed 42. Sigmoid (Platt) calibration per class on the
  calibration split: sigmoid rather than isotonic because some classes have ~100 calibration windows.
- Isolation Forest: 100 trees, 256 samples per tree (Liu et al. defaults), normal fit windows only, seed 42.
- Thresholds: lowest value with ≤ 1 in 10,000 calibration **normal** windows above it (floors 0.5 / 0.55).
  Stored in the bundle; `ML_XGB_THRESHOLD` / `ML_IFOREST_THRESHOLD` (Phase 6: admin settings) override them.
- Every run is logged to MLflow: parameters, feature list and version, dataset hash, split, calibration and test
  metrics, evaluation report and figures.

## Why these models (viva notes)
- **Tabular, small, structured features → gradient-boosted trees**: strong on mixed-scale tabular data without
  feature scaling, captures interactions (e.g. a parameter write is only suspicious from an unknown sender),
  < 1 ms per batch, and exact SHAP values for every alert.
- **Isolation Forest as the safety net** for attacks without labels: it is trained without attack data, so it can
  flag traffic unlike normal flight. In this data it adds little (see limitations) — reported, not hidden.
- **Rule baseline next to the models** (FR-18): physical and protocol limits on the same features. The models must
  beat it on the same held-out windows, and they do by a wide margin; the baseline also shows *why* rules are not
  enough (it cannot name parameter / mission / telemetry tampering at all and mistakes parameter downloads for
  flooding).
- **Fast-path rules** alert on a single message (unknown sys_id sending a command; one sys_id from two endpoints)
  without waiting for a window, so the deployed system is faster than either part.

## Evaluation (held-out runs only)
See `docs/evaluation.md` for every number, the confusion matrices, per-class ROC-AUC, false alarms per hour,
latency per run, calibration and the generalisation experiments. Inference cost: `ml/bench_results/
inference_latency.json` (NFR-4).

Headline numbers for model `xgb-2026-12-04-9428` (MLflow run `9f38cc9b9ab34f3ea934cfa41c8e5219`; retrained after
the window-boundary fix, ADR-0009), synthetic data, 48 held-out attack runs (seeds 4–5) and 2.99 drone-hours of
held-out normal flight:

| Metric | Result | Target |
|---|---|---|
| Macro-F1 (9 classes, Sentinel policy) | 0.989 (rule baseline 0.425) | ≥ 0.90 |
| Recall `command_injection` / `param_tampering` / `mission_tampering` | 0.982 / 1.000 / 1.000 | ≥ 0.95 |
| Lowest per-class F1 | 0.968 (`spoofed_sysid`) | ≥ 0.80 |
| False alarms per hour of normal flight | 0 (95 % upper bound 1.0) | ≤ 1 |
| Detection latency p95 / p99 (fast path + models, data time) | 101 ms / 101 ms | < 500 ms / < 1 s |
| Fast-path rule (b) p95 (one sys_id, two endpoints) | 979 ms | < 200 ms — **not met** |
| Inference cost per window p50 / p95 / p99 (`make -C ml bench`) | 0.52 / 2.44 / 2.59 ms | p95 < 30 ms |
| Isolation Forest alone: recall / ROC-AUC (attack vs. normal) | 0.103 / 0.981 | — |
| Thresholds (from calibration split) | XGBoost 0.50 (floor), IsoForest 0.772 | — |

Rule (b) can only fire when the impersonated sender transmits again after the intruder; for the GCS (1 Hz
heartbeat) that takes up to ~1 s. The window models still detect those runs within 101 ms p95.

## Limitations and risks
- **Synthetic data.** The traffic is generated, and the attacks were written by the same author as the detector.
  Results show the method works and how it compares; they are not a claim about real flights. Phase 7 repeats the
  evaluation on recorded PX4 SITL traffic.
- **Sender novelty dominates.** The strongest features are "unknown sys_id / endpoint". An attacker that sends
  from the real GCS endpoint with the real sys_id (possible on a shared host or with MAVLink 1) is much harder to
  see; only the physics and consistency features remain. MAVLink 2 signing is the real fix (threat T14).
- **Unseen attack types** are mostly caught by the classifier as *another* attack type, not by the Isolation
  Forest; detection of unseen types is partial (leave-one-type-out table in the evaluation).
- **Window labels near attack boundaries** are noisy (a window with one attacker packet is labelled as the
  attack), which caps window-level recall; run-level detection is the operational measure.
- **Bundles are pickles.** `ModelBundle.load` refuses a `model.joblib` whose sha256 differs from its
  `metadata.json`; load only bundles you trained.

## Ethics and safety
The model only raises alerts. It never changes system state: any block goes through the agent's approval request
and an admin's decision (CLAUDE.md). Attack data was generated only against the local simulation (localhost
guard, Phase 3b). No personal data is involved.
