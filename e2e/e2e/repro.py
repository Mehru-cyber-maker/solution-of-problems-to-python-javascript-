"""ML reproduction (FR-62, NFR-32, M-16): rebuild the dataset, retrain and re-evaluate from scratch.

The pipeline is the ML service's own ``make data dataset train evaluate``. Every output goes to the
run's work directory, so the committed model (``models/current``) and the committed report are
never touched. The result passes when the dataset hash is identical and the macro-F1 of the
XGBoost classifier and of the deployed policy are within ``TOLERANCE`` of the committed
evaluation (``models/current/evaluation.json``).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from e2e.config import ROOT

TOLERANCE = 0.01
METHODS = ("xgb", "policy")


def macro_f1(evaluation: dict[str, Any]) -> dict[str, float]:
    return {
        m: float(evaluation["methods"][m]["macro_f1"])
        for m in METHODS
        if m in evaluation.get("methods", {})
    }


def compare(reference: dict[str, Any], rerun: dict[str, Any]) -> dict[str, Any]:
    ref, new = macro_f1(reference), macro_f1(rerun)
    deltas = {m: new[m] - ref[m] for m in ref if m in new}
    same_hash = reference.get("dataset_hash") == rerun.get("dataset_hash")
    return {
        "reference": {
            "dataset_hash": reference.get("dataset_hash"),
            "model_version": reference.get("model_version"),
            "commit": reference.get("commit"),
            "macro_f1": ref,
        },
        "rerun": {
            "dataset_hash": rerun.get("dataset_hash"),
            "model_version": rerun.get("model_version"),
            "macro_f1": new,
        },
        "delta": deltas,
        "same_dataset_hash": same_hash,
        "within_tolerance": bool(deltas) and all(abs(d) <= TOLERANCE for d in deltas.values()),
        "tolerance": TOLERANCE,
        "passed": same_hash and bool(deltas) and all(abs(d) <= TOLERANCE for d in deltas.values()),
    }


def reproduce(work: Path, reference: Path) -> dict[str, Any]:
    work.mkdir(parents=True, exist_ok=True)
    model = work / "model"
    args = [
        "make",
        "-C",
        str(ROOT / "ml"),
        "data",
        "dataset",
        "train",
        "evaluate",
        f"PYTHON={sys.executable}",
        f"DATA={work / 'synth'}",
        f"DATASET={work / 'dataset.parquet'}",
        f"MODEL={model}",
        f"REPORT={work / 'evaluation.md'}",
        f"FIGURES={work / 'figures'}",
        f"CARD={work / 'dataset_card.md'}",
    ]
    t0 = time.time()
    with (work / "pipeline.log").open("w") as logf:
        proc = subprocess.run(  # noqa: S603 - the repo's own Makefile
            args,
            stdout=logf,
            stderr=subprocess.STDOUT,
            check=False,
            cwd=ROOT / "ml",
            env=os.environ | {"MLFLOW_TRACKING_URI": f"sqlite:///{work / 'mlflow.db'}"},
        )
    out: dict[str, Any] = {"seconds": time.time() - t0, "exit_code": proc.returncode}
    if proc.returncode != 0:
        tail = (work / "pipeline.log").read_text().splitlines()[-20:]
        return {**out, "passed": False, "error": "\n".join(tail)}
    ref = json.loads(reference.read_text())
    new = json.loads((model / "evaluation.json").read_text())
    return {**out, **compare(ref, new)}
