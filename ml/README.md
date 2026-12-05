# ML — dataset, training, evaluation, inference

**Status:** Phase 3c implemented. Results: [`docs/evaluation.md`](../docs/evaluation.md) ·
data: [`docs/dataset_card.md`](../docs/dataset_card.md) · models: [`model_card.md`](model_card.md) ·
decisions: [ADR-0004](../docs/adr/0004-synthetic-dataset-and-run-level-split.md),
[ADR-0005](../docs/adr/0005-features-v2-and-builtin-treeshap.md).

## What is here
| Module | Does | Requirement |
|---|---|---|
| `ml/dataset.py` | joins `mav:messages` + `mav:labels` into labelled 1 s / 100 ms windows (parquet) + dataset card and hash | FR-15 |
| `ml/split.py` | run-level, time-aware fit / calibration / test split; leakage check; generalisation split | FR-17 |
| `ml/rules.py` | rule baseline (window features) and fast-path rules (per message), incl. (c) `telemetry_physics`: altitude, attitude and battery consistency (ADR-0015) | FR-18, FR-24 |
| `ml/train.py`, `ml/bundle.py` | XGBoost (9 classes, balanced weights, sigmoid-calibrated) + Isolation Forest (normal only); thresholds from the calibration split; hash-checked bundle | FR-19, FR-20 |
| `ml/explain.py` | per-alert top SHAP features and global importance (TreeSHAP) | FR-20 |
| `ml/tracking.py` | MLflow: params, metrics, dataset hash, artifacts; registry `sentinel-classifier`, alias `serving` | FR-22 |
| `ml/evaluate.py`, `ml/report.py` | held-out metrics, baseline vs. models, false alarms / h, latency, experiments → `docs/evaluation.md` | M-1…M-6 |
| `ml/engine.py` | windows → scores → alerts; fast path; de-duplication (pure, no I/O) | FR-23, FR-25 |
| `ml/service.py` | Redis consumer group on `mav:messages` → `mav:alerts`; `/healthz` `/readyz` `/metrics` | FR-23 |
| `ml/components.py` | `affected_components` per alert (`docs/drone-anatomy.md` §5) | ADR-0002 |

Features come from `dronenet_common.features` — one implementation for the dataset builder and the service
(`tests/test_inference_engine.py::test_train_serve_parity` checks every window).

## Run
```bash
# from the repo root, once:
make setup                                   # .venv with every Python service (editable)
cd ml
make pipeline PYTHON=../.venv/bin/python     # data -> dataset -> train -> evaluate (~20 min, 4 cores)
#   make data      synthetic recording -> ../data/synth            (ADR-0004; ~2 min)
#   make dataset   windows -> ../data/dataset.parquet + ../docs/dataset_card.md
#   make train     -> ../models/current (bundle) + MLflow run + registry alias "serving"
#   make evaluate  -> ../docs/evaluation.md + ../docs/img/eval/*.png (+ metrics into the MLflow run)

# on the developer machine, from a real recording instead of the synthetic one:
# (compose Redis has ACL users, NFR-18: connect as ml, which may read mav:messages and mav:labels)
../.venv/bin/python -m ml build-dataset --redis-url "redis://ml:$REDIS_ML_PASSWORD@localhost:6379/0" --out ../data/dataset.parquet

# inference service (needs Redis and a trained bundle)
../.venv/bin/python -m ml serve              # or: docker compose --profile ml up -d
curl -s localhost:9102/metrics               # ml_window_inference_ms, alerts_published_*, ...
```
MLflow: by default a local SQLite store (`ml/mlruns/mlflow.db`); `MLFLOW_TRACKING_URI=http://localhost:5000`
uses the compose MLflow server. Third-party telemetry of MLflow is forced off (`ml/config.py`).

## Configuration (environment)
| Variable | Default | Meaning |
|---|---|---|
| `REDIS_URL` | `redis://localhost:6379/0` | streams; against the compose Redis connect as the `ml` ACL user: `redis://ml:<REDIS_ML_PASSWORD>@…` (NFR-18) |
| `ML_MODEL_DIR` / `ML_MODEL_URI` | `models/current` / – | bundle directory, or an MLflow URI fetched into it (`models:/sentinel-classifier@serving`) |
| `ML_XGB_THRESHOLD`, `ML_IFOREST_THRESHOLD` | from the bundle | start-up alert thresholds; the admin settings override them at run time (below) |
| `ML_SETTINGS_POLL_S` | 0.5 | how often `mav:settings` is checked for a new admin snapshot |
| `ML_DEDUP_WINDOW_S`, `ML_ALERT_UPDATE_S` | 10, 2 | de-duplication window; min interval between updates of a growing alert |
| `SENSOR_DRONES`, `SENSOR_DRONE_HOST`, `SENSOR_DRONE_BASE_PORT`, `SENSOR_GCS_HOST`, `SENSOR_GCS_PORT`, `SENSOR_GCS_SYS_IDS` | as the sensor | what the legitimate system looks like (features compare against it) |
| `ML_METRICS_HOST`, `ML_METRICS_PORT` | 127.0.0.1, 9102 | health and metrics endpoint |

## Admin settings at run time (FR-26, ADR-0008)
The backend writes a full snapshot of the detection settings to Redis `mav:settings`
(`contracts/detection_settings.schema.json`) whenever an admin changes one, and once at start. The service
reads the newest snapshot every `ML_SETTINGS_POLL_S` and applies it between two batches — no restart:
- **thresholds:** global classifier threshold, Isolation Forest threshold, and one classifier threshold per
  attack type (the predicted type's threshold applies; a type without one uses the global threshold). Each value
  comes from the snapshot if set there, else `ML_*`, else the bundle;
- **fast-path rules:** `unknown_sysid_command`, `sysid_two_endpoints` and `telemetry_physics` on/off (a switched-off rule keeps its
  history, so switching it back on needs no warm-up).

An invalid snapshot is logged, counted (`ml_settings_invalid_total`) and ignored; the settings in force stay.
`/metrics` shows what is in force (`ml_threshold`, `ml_attack_threshold`, `ml_rule_enabled`, `ml_settings_info`),
`/readyz` the active `settings_id`.

## Alerts
`mav:alerts` entries follow `contracts/alert.schema.json`. One open alert per (drone, attack type, attacker
endpoint); repeats within 10 s add evidence and **re-publish the same `alert_id`** (at most every 2 s), so
consumers upsert by `alert_id` (ADR-0004 §5). Rule alerts have `model_version` `rule-<name>` and no SHAP
features; model alerts carry `xgb-…` or `iforest-…` and the top 5 SHAP features of the alerted class.

## Test, lint, bench
```bash
make -C ml test PYTHON=$PWD/.venv/bin/python     # ~30 s; mini fixture, fakeredis, local SQLite MLflow
make -C ml lint PYTHON=$PWD/.venv/bin/python
make -C ml bench PYTHON=$PWD/.venv/bin/python    # NFR-4 -> ml/bench_results/inference_latency.json
```
Tests never need PX4, Docker or the network. `fixtures/synth_mini/` is regenerated byte-for-byte by
`scripts/make_labelled_dataset.py --mini` (`tests/test_harness.py`, needs the attacks and sensor packages).

## Dependencies
`dronenet_common` (from `../common`) is installed next to this package, not declared as a pip dependency, so pip
can never resolve it from PyPI (dependency-confusion guard, ADR-0001). XGBoost is the CPU-only wheel
(`xgboost-cpu`, no 400 MB CUDA download). `mlflow-skinny` (client) matches the compose server version.
Model bundles are joblib pickles: `ModelBundle.load` refuses a file whose sha256 differs from its metadata —
only load bundles you trained.
