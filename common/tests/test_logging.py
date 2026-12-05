"""Structured JSON logs (NFR-31): service, correlation IDs and latency_ms as valid JSON fields."""

from __future__ import annotations

import io
import json
import logging
import math
from collections.abc import Iterator

import pytest

from dronenet_common.logs import JsonFormatter, setup_logging


@pytest.fixture
def capture() -> Iterator[tuple[logging.Logger, io.StringIO]]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter("sensor"))
    logger = logging.getLogger("test.logs")
    logger.handlers[:] = [handler]
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    yield logger, stream
    logger.handlers.clear()


def lines(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_record_has_service_level_logger_message_and_utc_epoch_ts(capture) -> None:  # type: ignore[no-untyped-def]
    logger, stream = capture
    logger.warning("blocking %s", "sender")
    [rec] = lines(stream)
    assert rec["service"] == "sensor"
    assert rec["level"] == "warning"
    assert rec["logger"] == "test.logs"
    assert rec["msg"] == "blocking sender"
    assert isinstance(rec["ts"], float)
    assert rec["ts"] > 1_700_000_000


def test_correlation_ids_and_latency_are_top_level_fields(capture) -> None:  # type: ignore[no-untyped-def]
    logger, stream = capture
    logger.info(
        "hop", extra={"run_id": "r1", "alert_id": "a1", "approval_id": "p1", "latency_ms": 3.25}
    )
    [rec] = lines(stream)
    assert (rec["run_id"], rec["alert_id"], rec["approval_id"], rec["latency_ms"]) == (
        "r1",
        "a1",
        "p1",
        3.25,
    )


def test_awkward_extras_still_give_valid_json(capture) -> None:  # type: ignore[no-untyped-def]
    logger, stream = capture
    logger.info("x", extra={"raw": b"\x01\xff", "nan": math.nan, "pair": (1, 2), "obj": object()})
    [rec] = lines(stream)
    assert rec["raw"] == "01ff"
    assert rec["nan"] is None
    assert rec["pair"] == [1, 2]
    assert isinstance(rec["obj"], str)


def test_exceptions_are_included(capture) -> None:  # type: ignore[no-untyped-def]
    logger, stream = capture
    try:
        raise ValueError("boom")
    except ValueError:
        logger.exception("failed")
    [rec] = lines(stream)
    assert "ValueError: boom" in str(rec["exc"])


def test_setup_logging_installs_one_json_handler_on_root() -> None:
    root = logging.getLogger()
    saved, level = root.handlers[:], root.level
    try:
        setup_logging("backend", "debug")
        setup_logging("backend", "debug")  # idempotent: no duplicate handlers
        assert len(root.handlers) == 1
        assert root.level == logging.DEBUG
        assert isinstance(root.handlers[0].formatter, JsonFormatter)
    finally:
        root.handlers[:] = saved
        root.setLevel(level)
