"""``python -m ml``: build-dataset -> train -> evaluate on the mini fixture (no network)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from tests.conftest import MINI

import ml
from dronenet_common import SCHEMA_VERSION
from ml.__main__ import main, parser
from ml.bundle import ModelBundle
from ml.dataset import load_dataset


def test_package_metadata() -> None:
    assert ml.__version__
    assert SCHEMA_VERSION == 1


def test_default_command_is_the_service() -> None:
    assert parser().parse_args([]).command is None


@pytest.mark.parametrize("argv", [["build-dataset", "--messages", "m.jsonl", "--out", "x.parquet"]])
def test_labels_are_required_with_message_files(argv: list[str]) -> None:
    assert main(argv) == 2


def test_pipeline_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SENSOR_DRONES", "2")
    data, model = tmp_path / "ds.parquet", tmp_path / "model"
    uri = f"sqlite:///{tmp_path}/mlruns/mlflow.db"
    assert (
        main(
            [
                "build-dataset",
                "--messages",
                str(MINI / "messages.jsonl.gz"),
                "--labels",
                str(MINI / "labels.jsonl"),
                "--out",
                str(data),
                "--card",
                str(tmp_path / "card.md"),
            ]
        )
        == 0
    )
    ds = load_dataset(data)
    assert ds.card["source"]["synthetic"] is True
    assert "Dataset card" in (tmp_path / "card.md").read_text(encoding="utf-8")

    assert (
        main(
            [
                "train",
                "--dataset",
                str(data),
                "--out",
                str(model),
                "--tracking-uri",
                uri,
            ]
        )
        == 0
    )
    bundle = ModelBundle.load(model)
    assert bundle.mlflow_run_id  # written back after logging
    assert bundle.dataset_hash == ds.card["dataset_hash"]

    report = tmp_path / "evaluation.md"
    assert (
        main(
            [
                "evaluate",
                "--dataset",
                str(data),
                "--model",
                str(model),
                "--labels",
                str(MINI / "labels.jsonl"),
                "--messages",
                str(MINI / "messages.jsonl.gz"),
                "--report",
                str(report),
                "--figures",
                str(tmp_path / "fig"),
                "--no-experiments",
                "--tracking-uri",
                uri,
            ]
        )
        == 0
    )
    res = json.loads((model / "evaluation.json").read_text(encoding="utf-8"))
    assert res["model_version"] == bundle.model_version
    assert res["test_set"]["seeds"] == [3]  # held-out seed only
    text = report.read_text(encoding="utf-8")
    assert bundle.mlflow_run_id in text
    assert "M-1" in text
    assert (tmp_path / "fig" / "confusion_policy.png").exists()
