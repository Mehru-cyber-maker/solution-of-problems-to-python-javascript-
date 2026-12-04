"""Fixtures for the agent tools: a small model bundle trained on the committed mini dataset."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from dronenet_common import MavMessage
from dronenet_common.features import FeatureContext

ROOT = Path(__file__).resolve().parents[3]
MINI = ROOT / "fixtures" / "synth_mini"
# The mini dataset's legitimate system: 2 drones on 14580/14581, the GCS on 14550 (sys_id 255).
MINI_CTX = FeatureContext(
    known_sys_ids=frozenset({1, 2, 255}),
    known_endpoints=frozenset({("127.0.0.1", 14580), ("127.0.0.1", 14581), ("127.0.0.1", 14550)}),
)


@pytest.fixture(scope="session")
def mini_model_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Train and save a small bundle (~3 s) with the same code the ml service uses."""
    pytest.importorskip("ml.train", reason="the ml package is not installed")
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
        dataset,
        run_level_split(dataset.frame),
        TrainOptions(n_estimators=60),
        now=1_764_720_000.0,
    )
    return bundle.save(tmp_path_factory.mktemp("model") / "current")


@pytest.fixture(scope="session")
def mini_entries() -> list[tuple[str, MavMessage]]:
    with gzip.open(MINI / "messages.jsonl.gz", "rt", encoding="utf-8") as f:
        rows = [json.loads(line) for line in f]
    return [(r["id"], MavMessage.model_validate(r["msg"])) for r in rows]
