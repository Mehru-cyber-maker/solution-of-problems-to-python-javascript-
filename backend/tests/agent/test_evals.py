"""FR-49: the agent eval set is well-formed and its offline score is enforced in CI.

The reference mode must keep a perfect score (it regression-tests the pipeline around the model);
the no-LLM baseline must never block. Set ``EVAL_REPORT_DIR`` to also write the reports (CI
uploads them as an artifact).
"""

from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path

import pytest

from agent.evals.cases import EvalCase, expected_decision, load_cases
from agent.evals.run_evals import llm_for, run_cases, seed
from dronenet_common.schemas import validate
from tests.agent.conftest import MINI, MINI_CTX
from tests.conftest import Api


@pytest.fixture(scope="module")
def cases() -> list[EvalCase]:
    return load_cases()


def test_cases_are_well_formed_and_balanced(cases: list[EvalCase]) -> None:
    assert 18 <= len(cases) <= 25
    assert len({c.case_id for c in cases}) == len(cases)
    counts = Counter(c.expected for c in cases)
    assert set(counts) == {"block_sender", "monitor", "dismiss"}
    assert min(counts.values()) >= 4
    attack_types = {c.tags[1] for c in cases if c.expected == "block_sender"}
    assert len(attack_types) == 8  # every simulated attack type has a block case
    for c in cases:
        validate("alert", c.alert)
        assert c.must_cite
        assert {m.removeprefix("msg:") for m in c.must_cite} <= set(c.alert["evidence_msg_ids"])


def test_expected_decisions_follow_from_the_labels(
    cases: list[EvalCase], mini_entries: list
) -> None:  # type: ignore[type-arg]
    """Recompute every expected decision from the recording and the labels alone."""
    by_id = {sid: m for sid, m in mini_entries}
    labels = [json.loads(line)["label"] for line in (MINI / "labels.jsonl").open()]
    runs = {lb["scenario_id"]: lb for lb in labels if lb["phase"] == "start"}
    for c in cases:
        ev = {(by_id[i].src_ip, by_id[i].src_port) for i in c.alert["evidence_msg_ids"]}
        run = runs.get(c.scenario_id) if c.scenario_id else None
        attacker = (run["attacker"]["ip"], run["attacker"]["port"]) if run else None
        if run:
            assert run["target_sys_id"] == c.alert["drone_id"]
        got = expected_decision(
            evidence_endpoints=ev, known_endpoints=MINI_CTX.known_endpoints, attacker=attacker
        )
        assert got == c.expected, c.case_id


async def _run(api: Api, cases: list[EvalCase], mode: str, mini_model_dir: Path):  # type: ignore[no-untyped-def]
    await seed(api.state, cases)
    llm, cfg = llm_for(mode)
    report = await run_cases(
        api.state, cases, mode=mode, llm=llm, bundle_dir=mini_model_dir, cfg=cfg
    )
    out_dir = os.environ.get("EVAL_REPORT_DIR")
    if out_dir:
        path = Path(out_dir) / f"agent-eval-{mode}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.with_suffix(".md").write_text(report.markdown(), encoding="utf-8")
        path.with_suffix(".json").write_text(json.dumps(report.to_dict(), indent=2) + "\n")
    return report


async def test_offline_eval_reference_analyst_scores_perfectly(
    api: Api, cases: list[EvalCase], mini_model_dir: Path
) -> None:
    report = await _run(api, cases, "reference", mini_model_dir)
    s = report.summary()
    failed = [r.case_id for r in report.results if not r.passed]
    assert s["score"] == 1.0, (failed, report.markdown())
    assert s["false_blocks"] == 0
    assert s["total_cost_usd"] == 0.0
    assert "**Score** (decision + must-cite + checker) | **100%**" in report.markdown()


async def test_offline_eval_no_llm_baseline_never_blocks(
    api: Api, cases: list[EvalCase], mini_model_dir: Path
) -> None:
    report = await _run(api, cases, "no-llm", mini_model_dir)
    s = report.summary()
    assert s["false_blocks"] == 0
    assert {r.decision for r in report.results} == {"monitor"}  # never on unreviewed output
    assert all(r.status == "degraded" for r in report.results)
    assert s["checker_pass_rate"] == 1.0  # the deterministic report is grounded too
    monitor_share = Counter(c.expected for c in cases)["monitor"] / len(cases)
    assert s["decision_accuracy"] == pytest.approx(monitor_share, abs=5e-5)  # rounded to 4 places
