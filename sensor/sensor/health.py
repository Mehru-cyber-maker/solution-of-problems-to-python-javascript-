"""Minimal HTTP endpoint: /healthz (process up), /readyz (dependencies), /metrics (Prometheus)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable

from sensor.metrics import Metrics


async def serve_health(
    host: str, port: int, metrics: Metrics, readiness: Callable[[], dict[str, bool]]
) -> asyncio.Server:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            request_line = (await asyncio.wait_for(reader.readline(), timeout=2)).decode(
                errors="replace"
            )
            parts = request_line.split()
            path = parts[1] if len(parts) >= 2 else "/"
            if path == "/healthz":
                status, ctype, body = 200, "application/json", json.dumps({"status": "ok"})
            elif path == "/readyz":
                checks = readiness()
                status = 200 if all(checks.values()) else 503
                ctype, body = "application/json", json.dumps({"ready": status == 200, **checks})
            elif path == "/metrics":
                status, ctype, body = 200, "text/plain; version=0.0.4", metrics.render()
            else:
                status, ctype, body = 404, "application/json", json.dumps({"error": "not found"})
            reason = {200: "OK", 404: "Not Found", 503: "Service Unavailable"}[status]
            payload = body.encode()
            writer.write(
                f"HTTP/1.1 {status} {reason}\r\nContent-Type: {ctype}\r\n"
                f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode() + payload
            )
            await writer.drain()
        except (TimeoutError, ConnectionError):
            pass
        finally:
            writer.close()

    return await asyncio.start_server(handle, host, port)
