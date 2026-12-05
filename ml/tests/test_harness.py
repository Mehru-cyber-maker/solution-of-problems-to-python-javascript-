"""The synthetic harness (ADR-0004) is deterministic: it regenerates the mini fixture exactly."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from tests.conftest import MINI, ROOT

pytest.importorskip("attacks.generators", reason="needs the attacks package (CI installs it)")
pytest.importorskip("sensor.decode", reason="needs the sensor package (CI installs it)")


def _harness():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location(
        "harness", ROOT / "scripts" / "make_labelled_dataset.py"
    )
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["harness"] = mod  # dataclasses look their module up while the module runs
    spec.loader.exec_module(mod)
    return mod


def test_mini_fixture_is_reproducible(tmp_path: Path) -> None:
    assert _harness().main(["--mini", "--out", str(tmp_path)]) == 0
    committed = json.loads((MINI / "manifest.json").read_text(encoding="utf-8"))
    fresh = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert fresh["sha256"] == committed["sha256"]
    assert fresh["synthetic"] is True
