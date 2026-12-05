"""Stream names, caps and entry encoding."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from dronenet_common import Alert, MavMessage, streams
from dronenet_common.schemas import contracts_dir, validate

EXAMPLES = contracts_dir() / "examples"


def _alert() -> Alert:
    return Alert.model_validate_json(Path(EXAMPLES / "alert.json").read_text())


def test_stream_names_match_claude_md() -> None:
    assert streams.MESSAGES == "mav:messages"
    assert streams.ALERTS == "mav:alerts"
    assert streams.LABELS == "mav:labels"
    assert streams.CONTROL == "mav:control"
    assert streams.AGENT_STEPS == "agent:steps"


def test_maxlen_caps() -> None:
    assert streams.MAXLEN[streams.MESSAGES] == 1_000_000
    assert streams.MAXLEN[streams.SETTINGS] == 1_000  # snapshots: only the latest matters
    assert all(
        v == 100_000
        for k, v in streams.MAXLEN.items()
        if k not in (streams.MESSAGES, streams.SETTINGS)
    )
    assert set(streams.MAXLEN) == set(streams.STREAM_MODELS)


def test_encode_produces_single_schema_valid_json_field() -> None:
    fields = streams.encode_entry(_alert())
    assert list(fields) == ["data"]
    validate("alert", json.loads(fields["data"]))


@pytest.mark.parametrize("as_bytes", [False, True])
def test_round_trip_with_str_or_bytes_keys(as_bytes: bool) -> None:
    alert = _alert()
    fields: dict = streams.encode_entry(alert)
    if as_bytes:
        fields = {k.encode(): v.encode() for k, v in fields.items()}
    assert streams.decode_entry(Alert, fields) == alert


def test_decode_rejects_missing_field_and_wrong_contract() -> None:
    with pytest.raises(ValueError, match="no 'data' field"):
        streams.decode_entry(Alert, {"other": "{}"})
    with pytest.raises(ValidationError):
        streams.decode_entry(MavMessage, streams.encode_entry(_alert()))
