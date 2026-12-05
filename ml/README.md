# ML — dataset, training, evaluation, inference

**Status:** skeleton (Phase 1). Implemented in Phase 3c — see `PROMPTS.md`.

## Purpose
Builds labelled datasets from `mav:messages` + `mav:labels`, trains the anomaly model (Isolation Forest /
autoencoder) and the attack classifier (Random Forest / XGBoost) with SHAP explanations, logs every model to
MLflow, and runs the inference service (`mav:messages` → `mav:alerts`) on a sliding 1 s window with a
100 ms hop, plus fast-path rules. Features come from `dronenet_common` (single implementation, no
train/serve skew). Also contains `mlflow.Dockerfile` used by docker-compose.

## Run
```bash
# from the repo root, once:
make setup                      # .venv with every Python service + dronenet_common (editable)
.venv/bin/python -m ml

# container (build context is the repo root):
docker build -f ml/Dockerfile -t dronenet/ml .
```

## Test and lint
```bash
make -C ml test PYTHON=$PWD/.venv/bin/python
make -C ml lint PYTHON=$PWD/.venv/bin/python
```
Tests never need PX4, Docker or the network: they use `fixtures/` and mocks. Live tests are opt-in (`-m live`).

## Dependencies
`dronenet_common` (from `../common`) is installed next to this package, not declared as a pip
dependency, so pip can never resolve it from PyPI (dependency-confusion guard, ADR-0001).
Runtime dependencies arrive in Phase 3c: pandas, scikit-learn, xgboost, shap, mlflow, redis (PyTorch only for the autoencoder).
