# Build from the repo root so the shared package and contracts are available:
#   docker build -f backend/Dockerfile -t dronenet/backend .
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DRONENET_CONTRACTS_DIR=/app/contracts

WORKDIR /app
COPY contracts/ contracts/
COPY common/ common/
COPY ml/ ml/
COPY attacks/ attacks/
COPY scenarios/ scenarios/
COPY backend/ backend/
# The agent's run_anomaly_model tool imports the ml package as a library (same features, bundle
# and SHAP as the inference service); the bundle itself is mounted at ML_MODEL_DIR.
# The attack simulator and the scenario files are for the Drone Anatomy "Run demo" (ADR-0015),
# which runs only with DEMO_MODE=true and only the scenarios the component catalogue lists.
RUN pip install ./common ./ml ./attacks ./backend

RUN useradd --create-home --uid 10001 sentinel
USER sentinel

EXPOSE 8000
CMD ["python", "-m", "app", "serve"]
