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

RUN useradd --create-home --uid 10001 sentinel \
    && mkdir -p /var/spool/dronenet-pcaps && chown sentinel /var/spool/dronenet-pcaps
USER sentinel
ENV SENSOR_PCAP_DIR=/var/spool/dronenet-pcaps
# UDP: drone side 14540+i, GCS side 14560+i; TCP 9101: /healthz /readyz /metrics (ADR-0003)
EXPOSE 14540-14542/udp 14560-14562/udp 9101

CMD ["python", "-m", "sensor"]
