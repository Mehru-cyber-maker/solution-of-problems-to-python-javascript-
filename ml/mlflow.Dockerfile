# MLflow tracking server used by docker-compose (SQLite metadata in a volume, artefacts in MinIO).
FROM python:3.11-slim
ENV PIP_NO_CACHE_DIR=1 PYTHONUNBUFFERED=1
ARG MLFLOW_VERSION=3.18.0
RUN pip install "mlflow==${MLFLOW_VERSION}" boto3 \
 && useradd --create-home --uid 10001 mlflow \
 && mkdir -p /mlflow && chown mlflow /mlflow
USER mlflow
WORKDIR /mlflow
EXPOSE 5000
