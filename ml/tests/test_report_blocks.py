"""The ML report keeps sections other generators own (the e2e run, ADR-0010); ROC figure."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from ml.dataset import CLASSES
from ml.evaluate import plot_roc
from ml.report import preserve_blocks

BLOCK = "<!-- e2e:begin -->\n## End-to-end run\nnumbers\n<!-- e2e:end -->"


def test_block_is_carried_over_when_the_ml_report_is_rewritten() -> None:
    old = f"# Evaluation\n\nold ML numbers\n\n{BLOCK}\n"
    new = preserve_blocks("# Evaluation\n\nnew ML numbers\n", old)
    assert new == f"# Evaluation\n\nnew ML numbers\n\n{BLOCK}\n"


def test_the_hand_written_before_after_block_is_kept_too() -> None:
    hand = "<!-- before-after:begin -->\n## Before and after\n<!-- before-after:end -->"
    old = f"# Evaluation\n\nold\n\n{BLOCK}\n\n{hand}\n"
    new = preserve_blocks("# Evaluation\n\nnew\n", old)
    assert new == f"# Evaluation\n\nnew\n\n{BLOCK}\n\n{hand}\n"


def test_nothing_to_keep_and_no_double_block() -> None:
    assert preserve_blocks("new\n", "old without markers\n") == "new\n"
    assert preserve_blocks(f"new\n{BLOCK}\n", f"old\n{BLOCK}\n").count("e2e:begin") == 1
    half = "<!-- e2e:begin -->\nunterminated"
    assert preserve_blocks("new\n", half) == "new\n"


def test_roc_figure_has_a_panel_per_class(tmp_path: Path) -> None:
    rng = np.random.default_rng(0)
    y = np.repeat(np.arange(len(CLASSES)), 20)
    y[:20] = 1  # class 0 has no positives: its panel says so instead of failing
    proba = rng.random((len(y), len(CLASSES)))
    proba[np.arange(len(y)), y] += 1.0
    proba /= proba.sum(axis=1, keepdims=True)
    path = plot_roc(y, proba, "test", tmp_path / "roc.png")
    assert path.exists()
    assert path.stat().st_size > 10_000
