"""The agent eval set (FR-49): recorded alerts with the decision Sentinel should reach.

Cases come from the committed mini recording (``fixtures/synth_mini``): the ML inference engine
runs over the recorded traffic and its alerts are kept as recorded. The expected decision is
derived from the attack labels, never from the agent:

- ``block_sender`` - the alert falls in a labelled attack run on that drone and the labelled
  attacker endpoint is among the evidence packets (the block target would be the attacker);
- ``monitor`` - otherwise, if an evidence packet comes from an endpoint that is not configured
  (a benign monitoring tool, or a bystander during an attack): nothing to block, but an analyst
  should look;
- ``dismiss`` - every evidence packet comes from a configured drone or GCS endpoint and no attack
  is labelled: a false positive.

``must_cite`` lists the citations of which at least one must appear in the analysis: messages of
the sender that decides the case (the attacker or the unknown sender), or any evidence message for
a false positive.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from dronenet_common import Alert, MavMessage

ROOT = Path(__file__).resolve().parents[3]
MINI = ROOT / "fixtures" / "synth_mini"
CASES_FILE = Path(__file__).with_name("cases.jsonl")
DECISIONS = ("block_sender", "monitor", "dismiss")
# Messages a case needs in the database: the 60 s traffic-stats window before the alert, plus
# slack after it (context packets, the alert window, and a held flooding alert's statistics, which
# run to alert.ts + AGENT_FLOOD_HOLD_S, ADR-0016).
BEFORE_S, AFTER_S = 62.0, 6.0
TAIL_S = 2.0  # an alert up to this long after a run's ``end`` label still belongs to the run

Endpoint = tuple[str, int]


@dataclass
class EvalCase:
    case_id: str
    source: str  # how the alert was produced (engine thresholds), for the report
    scenario_id: str | None  # labelled attack run, None for normal traffic
    expected: str
    must_cite: list[str]
    alert: dict[str, Any]  # the recorded alert (contract JSON)
    notes: str = ""
    attacker: dict[str, Any] | None = None
    tags: list[str] = field(default_factory=list)

    def alert_model(self) -> Alert:
        return Alert.model_validate(self.alert)

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))


def load_cases(path: Path = CASES_FILE) -> list[EvalCase]:
    with path.open(encoding="utf-8") as f:
        return [EvalCase(**json.loads(line)) for line in f if line.strip()]


def save_cases(cases: Sequence[EvalCase], path: Path = CASES_FILE) -> None:
    path.write_text("".join(c.to_json() + "\n" for c in cases), encoding="utf-8")


def load_recording() -> list[tuple[str, MavMessage]]:
    import gzip

    with gzip.open(MINI / "messages.jsonl.gz", "rt", encoding="utf-8") as f:
        rows = [json.loads(line) for line in f]
    return [(r["id"], MavMessage.model_validate(r["msg"])) for r in rows]


def needed_messages(
    cases: Iterable[EvalCase], recording: Sequence[tuple[str, MavMessage]]
) -> list[tuple[str, MavMessage]]:
    """The recorded messages the cases' tools can reach (union of their time windows)."""
    spans = sorted((c.alert["ts"] - BEFORE_S, c.alert["ts"] + AFTER_S) for c in cases)
    out = []
    for sid, m in recording:
        if any(a <= m.ts <= b for a, b in spans):
            out.append((sid, m))
    return out


def expected_decision(
    *,
    evidence_endpoints: set[Endpoint],
    known_endpoints: frozenset[Endpoint],
    attacker: Endpoint | None,
) -> str:
    """The label-derived decision (see the module docstring)."""
    if attacker is not None and attacker in evidence_endpoints:
        return "block_sender"
    if evidence_endpoints - known_endpoints:
        return "monitor"
    return "dismiss"


def mini_bundle_dir(out: Path) -> Path:
    """Train the mini model bundle (deterministic, ~1 s) with the ml service's own code."""
    from ml.config import MlConfig, disable_outbound_telemetry

    disable_outbound_telemetry()
    from ml.dataset import build_dataset
    from ml.io import load_labels, load_messages
    from ml.split import run_level_split
    from ml.train import TrainOptions, train

    dataset = build_dataset(
        load_messages(MINI / "messages.jsonl.gz"),
        load_labels(MINI / "labels.jsonl"),
        MlConfig(drones=2).feature_context(),
        source={"kind": "files", "synthetic": True},
    )
    bundle = train(
        dataset, run_level_split(dataset.frame), TrainOptions(n_estimators=60), now=1_764_720_000.0
    )
    return Path(bundle.save(out))
