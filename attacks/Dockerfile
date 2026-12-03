# Build from the repo root so the shared package and contracts are available:
#   docker build -f attacks/Dockerfile -t dronenet/attacks .
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DRONENET_CONTRACTS_DIR=/app/contracts

WORKDIR /app
COPY contracts/ contracts/
COPY common/ common/
COPY attacks/ attacks/
RUN pip install ./common ./attacks

RUN useradd --create-home --uid 10001 sentinel
USER sentinel

CMD ["python", "-m", "attacks"]
