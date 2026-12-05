"""FR-15: windows are labelled by time interval + attacker endpoint; the dataset has a hash."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from tests.conftest import MINI_CFG, label, msg

from dronenet_common.features import FEATURE_NAMES, FEATURES_VERSION
from ml.dataset import (
    CLASSES,
    BuildOptions,
    Dataset,
    build_dataset,
    build_windows,
    card_markdown,
    dataset_hash,
    load_dataset,
    pair_labels,
    save_dataset,
)

T = 1000.0
ATTACKER = 14999


def _traffic() -> list:
    """Two drones with 10 Hz heartbeats; attacker packets on drone 1 inside and outside the
    labelled interval [T+2.0, T+3.5], and one on drone 2's link (not the target)."""
    out = []
    for k in range(70):  # T+0.05 ... T+6.95
        out.append(msg(T + 0.05 + k * 0.1, drone=1, sys_id=1, port=14580))
        out.append(msg(T + 0.05 + k * 0.1, drone=2, sys_id=2, port=14581))
    for t in (2.05, 2.55, 3.05, 5.55):  # 5.55: after end + skew -> not evidence
        out.append(msg(T + t, drone=1, sys_id=42, port=ATTACKER, msg_type="COMMAND_LONG"))
    out.append(msg(T + 2.3, drone=2, sys_id=42, port=ATTACKER, msg_type="COMMAND_LONG"))
    for k in range(30):  # a second block after a long silence: outside every run
        out.append(msg(T + 20.05 + k * 0.1, drone=1, sys_id=1, port=14580))
    out.sort(key=lambda m: m.ts)
    return out


def _labels() -> list:
    return [
        label(T + 2.0, "start", port=ATTACKER),
        label(T + 3.5, "end", port=ATTACKER),
    ]


@pytest.fixture(scope="module")
def frame():  # type: ignore[no-untyped-def]
    return build_windows(_traffic(), _labels(), MINI_CFG.feature_context())


def _at(frame, drone: int, t: float):  # type: ignore[no-untyped-def]
    row = frame[(frame.drone_id == drone) & np.isclose(frame.window_end, T + t)]
    assert len(row) == 1, (drone, t)
    return row.iloc[0]


def test_windows_with_attacker_packets_in_the_interval_get_the_attack_label(frame) -> None:  # type: ignore[no-untyped-def]
    d1 = frame[(frame.drone_id == 1) & (frame.window_end < T + 10)]
    attack = d1[d1.label == "command_injection"]
    # Hand-computed: packets at +2.05, +2.55, +3.05 fall in (t-1, t] for t in [+2.1, +4.0].
    assert np.allclose(sorted(attack.window_end - T), np.arange(2.1, 4.01, 0.1))
    assert _at(frame, 1, 3.1).n_attack_msgs == 2  # +2.55 and +3.05
    assert _at(frame, 1, 2.1).n_attack_msgs == 1
    assert _at(frame, 1, 2.0).label == "normal"  # before the first attack packet
    assert _at(frame, 1, 4.1).label == "normal"  # window no longer holds an attack packet


def test_packets_outside_the_interval_or_on_another_link_are_not_labelled(frame) -> None:  # type: ignore[no-untyped-def]
    assert _at(frame, 1, 5.6).label == "normal"  # +5.55 is after end + skew
    assert _at(frame, 1, 5.6).unknown_endpoint_count == 1  # ...although the feature sees it
    assert (frame[frame.drone_id == 2].label == "normal").all()  # drone 2 was not the target


def test_run_and_normal_groups(frame) -> None:  # type: ignore[no-untyped-def]
    run = frame[frame.window_end < T + 10]
    assert run.group.nunique() == 1
    assert run.group_kind.iloc[0] == "attack_run"
    assert run.seed.iloc[0] == 1  # parsed from ds-command_injection-0-1
    assert run.param_set.iloc[0] == 0
    later = frame[frame.window_end > T + 15]
    assert (later.group_kind == "normal").all()
    assert later.run_id.isna().all()
    assert later.group.nunique() == 1


def test_groups_inside_a_train_only_span_are_marked_as_a_whole(frame) -> None:  # type: ignore[no-untyped-def]
    assert not frame.train_only.any()  # no spans: nothing is training-only
    # A span that covers only part of the second block still marks that whole group (ADR-0018).
    marked = build_windows(
        _traffic(), _labels(), MINI_CFG.feature_context(), train_only_spans=[(T + 21, T + 22)]
    )
    later = marked.window_end > T + 15
    assert marked.loc[later, "train_only"].all()
    assert not marked.loc[~later, "train_only"].any()


def test_frame_has_metadata_then_every_feature(frame) -> None:  # type: ignore[no-untyped-def]
    assert list(frame.columns[-len(FEATURE_NAMES) :]) == list(FEATURE_NAMES)
    assert list(frame.label.cat.categories) == list(CLASSES)


def test_pair_labels_handles_missing_ends_and_orphans() -> None:
    lbls = [
        label(T, "start", params={"duration_s": 4.0}),  # crashed: no end label
        label(T + 9.0, "end", port=1, run_id="22222222-2222-4222-8222-222222222222"),  # orphan
    ]
    ivs = pair_labels(lbls)
    assert len(ivs) == 1
    assert ivs[0].end == pytest.approx(T + 4.0)


def test_mini_fixture_labels_every_run_with_its_own_type_only(
    mini_dataset: Dataset,
) -> None:
    f = mini_dataset.frame
    runs = f[f.group_kind == "attack_run"]
    for _run_id, run in runs.groupby("run_id"):
        attack_labels = set(run.label.astype(str)) - {"normal"}
        assert attack_labels == {run.run_attack_type.iloc[0]}, attack_labels
    assert mini_dataset.card["n_attack_runs"] == 24
    assert mini_dataset.card["seeds"] == [1, 2, 3]
    assert sum(mini_dataset.card["windows_per_class"].values()) == len(f)


def test_hash_is_deterministic_and_sensitive_to_labels(mini_messages, mini_labels) -> None:  # type: ignore[no-untyped-def]
    ctx = MINI_CFG.feature_context()
    a = build_dataset(mini_messages, mini_labels, ctx).card["dataset_hash"]
    b = build_dataset(mini_messages, mini_labels, ctx).card["dataset_hash"]
    assert a == b
    fewer = build_dataset(mini_messages, mini_labels[2:], ctx).card["dataset_hash"]
    assert fewer != a
    wider = build_dataset(mini_messages, mini_labels, ctx, opts=BuildOptions(skew_s=2.0))
    assert wider.card["build_options"]["skew_s"] == 2.0


def test_save_load_roundtrip_keeps_the_hash(mini_dataset: Dataset, tmp_path: Path) -> None:
    path = tmp_path / "ds.parquet"
    save_dataset(mini_dataset, path)
    loaded = load_dataset(path)
    assert dataset_hash(loaded.frame) == mini_dataset.card["dataset_hash"]
    assert loaded.card["features_version"] == FEATURES_VERSION
    md = card_markdown(loaded.card)
    assert mini_dataset.card["dataset_hash"] in md
    assert "**synthetic**" in md
