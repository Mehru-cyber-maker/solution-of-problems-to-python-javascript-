# Build from the repo root so the shared package and contracts are available:
#   docker build -f sensor/Dockerfile -t dronenet/sensor .
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DRONENET_CONTRACTS_DIR=/app/contracts

WORKDIR /app
COPY contracts/ contracts/
COPY common/ common/
COPY sensor/ sensor/
RUN pip install ./common ./sensor

RUN useradd --create-home --uid 10001 sentinel
USER sentinel

CMD ["python", "-m", "sensor"]
