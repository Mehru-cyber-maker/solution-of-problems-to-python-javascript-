"""Generate ``cases.jsonl`` from the mini recording: ``python -m agent.evals.build_cases``.

Runs the ML inference engine over ``fixtures/synth_mini`` twice: at the model's own thresholds
(attack alerts and the false positives it really raises) and at a lowered threshold (to record
false positives whose evidence comes only from configured endpoints - the ``dismiss`` cases).
Selection is deterministic: per attack type the first alert of run 1 (and of run 2 for a few
types), every alert outside an attack run at the model's thresholds, alerts whose evidence misses
the attacker, and evenly spaced lowered-threshold false positives. Re-run after the recording or
the feature set changes; commit the result.
"""

from __future__ import annotations

import argparse
import dataclasses
import tempfile
from collections import Counter
from pathlib import Path

from agent.evals.cases import (
    CASES_FILE,
    MINI,
    TAIL_S,
    Endpoint,
    EvalCase,
    expected_decision,
    mini_bundle_dir,
    save_cases,
)

LOWERED_XGB, LOWERED_IFOREST = 0.3, 0.5
# The attack types the model most often confuses, and flooding (ADR-0016's sustained-flood rule).
SECOND_RUN_TYPES = ("replay", "spoofed_sysid", "flooding")
N_DISMISS = 5


def _alerts(bundle: object, cfg: object, msgs: list) -> list:  # type: ignore[type-arg]
    from ml.engine import InferenceEngine

    eng = InferenceEngine(bundle, cfg)  # type: ignore[arg-type]
    alerts = [a for m in msgs for a in eng.process(m)]
    alerts += eng.advance(msgs[-1].ts + 30.0)
    # The last update of each alert, in order of first publication. Updates keep ``ts``, and the
    # stable sort keeps publication order on ties: a rule alert on a message exactly at a window
    # end is published before that window's model alert (the window closes on a later message).
    final = {a.alert_id: a for a in alerts}
    return sorted(final.values(), key=lambda a: a.ts)


def build() -> list[EvalCase]:
    from ml.bundle import ModelBundle
    from ml.config import MlConfig
    from ml.io import load_labels, load_messages

    cfg = MlConfig(drones=2)
    known: frozenset[Endpoint] = frozenset(cfg.known_endpoints)
    msgs = load_messages(MINI / "messages.jsonl.gz")
    by_id = {m.stream_id: m for m in msgs}
    labels = load_labels(MINI / "labels.jsonl")
    starts = {lb.run_id: lb for lb in labels if lb.phase.value == "start"}
    ends = {lb.run_id: lb for lb in labels if lb.phase.value == "end"}
    runs = [(s, ends[rid].ts) for rid, s in starts.items()]

    with tempfile.TemporaryDirectory() as tmp:
        bundle = ModelBundle.load(mini_bundle_dir(Path(tmp) / "bundle"))
        default = _alerts(bundle, cfg, msgs)
        lowered = _alerts(
            bundle,
            dataclasses.replace(cfg, xgb_threshold=LOWERED_XGB, iforest_threshold=LOWERED_IFOREST),
            msgs,
        )

    def run_of(a, *, any_drone: bool = False):  # type: ignore[no-untyped-def]
        for s, end in runs:
            if s.ts <= a.ts <= end + TAIL_S and (any_drone or s.target_sys_id == a.drone_id):
                return s
        return None

    def case(a, source: str, tags: list[str], notes: str = "") -> EvalCase:  # type: ignore[no-untyped-def]
        ev = [by_id[i] for i in a.evidence_msg_ids if i in by_id]
        endpoints = {m.endpoint for m in ev}
        run = run_of(a)
        attacker = (run.attacker.ip, run.attacker.port) if run else None
        expected = expected_decision(
            evidence_endpoints=endpoints, known_endpoints=known, attacker=attacker
        )
        if expected == "block_sender":
            cite = [m.stream_id for m in ev if m.endpoint == attacker]
        elif expected == "monitor":
            cite = [m.stream_id for m in ev if m.endpoint not in known]
        else:
            cite = [m.stream_id for m in ev]
        return EvalCase(
            case_id="",
            source=source,
            scenario_id=run.scenario_id if run else None,
            expected=expected,
            must_cite=[f"msg:{i}" for i in cite],
            alert=a.model_dump(mode="json"),
            notes=notes,
            attacker=run.attacker.model_dump(mode="json") if run else None,
            tags=tags,
        )

    out: list[EvalCase] = []
    seen_runs: set[str] = set()
    for a in default:  # one block case per attack type (run 1), plus run 2 for a few types
        run = run_of(a)
        if run is None or run.scenario_id in seen_runs:
            continue
        n = run.scenario_id.rsplit("-", 1)[-1]
        if n == "1" or (n == "2" and run.attack_type.value in SECOND_RUN_TYPES):
            c = case(a, "engine", ["attack", run.attack_type.value])
            if c.expected == "block_sender":
                seen_runs.add(run.scenario_id)
                out.append(c)
    for a in default:  # what the deployed model really raises outside attacks, or off-target
        run = run_of(a)
        if run is None:  # no attack on this drone (another drone may be under attack)
            out.append(case(a, "engine", ["false_positive"], "alert on normal traffic"))
        elif run is not None:
            c = case(a, "engine", ["bystander"], "attack run, but the evidence misses the attacker")
            if c.expected != "block_sender":
                out.append(c)
    fps = [
        case(a, f"engine@xgb={LOWERED_XGB}", ["false_positive", "lowered_threshold"])
        for a in lowered
        if run_of(a, any_drone=True) is None
    ]
    unknown = [c for c in fps if c.expected == "monitor"]
    dismiss = [c for c in fps if c.expected == "dismiss"]
    out += unknown[:2]
    step = max(1, len(dismiss) // N_DISMISS)
    out += dismiss[::step][:N_DISMISS]
    for i, c in enumerate(out, start=1):
        c.case_id = f"case-{i:02d}"
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--out", type=Path, default=CASES_FILE)
    args = p.parse_args(argv)
    cases = build()
    save_cases(cases, args.out)
    counts = Counter(c.expected for c in cases)
    print(f"{len(cases)} cases -> {args.out}: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
