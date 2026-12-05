"""Verdicts, the Markdown section and its markers, the figure, and the reproduction comparison."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from e2e import report
from e2e.repro import TOLERANCE, compare

SAMPLE = Path(__file__).parent / "data" / "results_sample.json"


@pytest.fixture
def res() -> dict[str, Any]:
    return json.loads(SAMPLE.read_text())


def verdict(res: dict[str, Any], rid: str) -> bool | None:
    return {v[0]: v[3] for v in report.verdicts(res)}[rid]


def test_verdicts_follow_the_numbers(res: dict[str, Any]) -> None:
    assert verdict(res, "M-8") is True
    assert verdict(res, "M-12") is True
    assert verdict(res, "M-16 / NFR-32") is None  # skipped is not "met"
    bad = copy.deepcopy(res)
    bad["legit"]["lost"] = 1
    bad["controls"]["untraced"] = ["c1"]
    bad["agent"]["checker_failed_n"] = 1
    assert verdict(bad, "M-8") is False
    assert verdict(bad, "M-12") is False
    assert verdict(bad, "M-10 / FR-35") is False


def test_latency_verdict_uses_the_worst_attack_type(res: dict[str, Any]) -> None:
    fast = copy.deepcopy(res)
    for t in fast["detection"]["per_type"].values():
        t["first_correct_ms"].update(p95=100.0, p99=200.0)
    assert verdict(fast, "NFR-1 / M-5") is True
    fast["detection"]["per_type"]["replay"]["first_correct_ms"]["p95"] = 501.0
    assert verdict(fast, "NFR-1 / M-5") is False


def test_a_failed_check_is_never_reported_as_met(res: dict[str, Any]) -> None:
    res["agent"]["investigations"] = 0  # e.g. the agent check could not run
    assert verdict(res, "M-10 / FR-35") is False


def test_section_replaces_only_its_own_block(res: dict[str, Any], tmp_path: Path) -> None:
    doc = tmp_path / "evaluation.md"
    doc.write_text("# Evaluation\n\nML part.\n")
    fig = report.latency_figure(res["runs"], tmp_path / "img" / "lat.png")
    assert fig is not None
    assert fig.stat().st_size > 1000
    section = report.render(res, fig, doc)
    report.write_section(doc, section)
    report.write_section(doc, section.replace("Run ID", "Run id"))  # second run replaces the first
    text = doc.read_text()
    assert text.startswith("# Evaluation\n\nML part.\n")
    assert text.count(report.BEGIN) == 1
    assert text.count(report.END) == 1
    assert "| Run id |" in text
    assert "| Run ID |" not in text
    assert "](img/lat.png)" in text
    assert res["meta"]["run_id"] in text
    assert res["meta"]["commit"] in text


def test_no_figure_without_correct_detections(tmp_path: Path) -> None:
    assert (
        report.latency_figure(
            [{"attack_type": "replay", "first_correct_ms": None}], tmp_path / "x.png"
        )
        is None
    )


def ev(hash_: str, xgb: float, policy: float) -> dict[str, Any]:
    return {
        "dataset_hash": hash_,
        "methods": {"xgb": {"macro_f1": xgb}, "policy": {"macro_f1": policy}},
    }


def test_reproduction_needs_the_same_hash_and_f1_within_tolerance() -> None:
    ok = compare(ev("h", 0.989, 0.990), ev("h", 0.985, 0.991))
    assert ok["passed"]
    assert ok["same_dataset_hash"]
    assert ok["delta"]["xgb"] == pytest.approx(-0.004)
    assert not compare(ev("h", 0.989, 0.99), ev("other", 0.989, 0.99))["passed"]
    assert not compare(ev("h", 0.989, 0.99), ev("h", 0.989 - TOLERANCE - 0.001, 0.99))["passed"]
    assert not compare({"dataset_hash": "h", "methods": {}}, {"dataset_hash": "h", "methods": {}})[
        "passed"
    ]
