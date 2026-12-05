"""FR-23/24/25: same windows as training, alerts per contract, de-duplication."""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest
from tests.conftest import MINI_CFG, msg

from dronenet_common import Alert, AttackType
from dronenet_common.features import FEATURE_NAMES
from dronenet_common.schemas import validate
from ml.bundle import ModelBundle
from ml.dataset import Dataset, pair_labels
from ml.engine import AlertBook, InferenceEngine, WindowScore
from ml.io import Msg

EVIL = 14999


def _run(bundle: ModelBundle, msgs: list[Msg], **cfg) -> tuple[list[Alert], list[WindowScore]]:  # type: ignore[no-untyped-def]
    scored: list[WindowScore] = []
    eng = InferenceEngine(bundle, dataclasses.replace(MINI_CFG, **cfg), on_window=scored.append)
    alerts = [a for m in msgs for a in eng.process(m)]
    alerts += eng.advance(msgs[-1].ts + 0.1)
    return alerts, scored


@pytest.fixture(scope="module")
def mini_run(mini_bundle: ModelBundle, mini_messages: list[Msg]):  # type: ignore[no-untyped-def]
    return _run(mini_bundle, mini_messages)


def test_train_serve_parity(mini_run, mini_dataset: Dataset) -> None:  # type: ignore[no-untyped-def]
    """Every window the engine scores has exactly the features the dataset builder computed."""
    _, scored = mini_run
    f = mini_dataset.frame
    ref = {
        (int(d), round(float(t), 1)): i
        for i, (d, t) in enumerate(zip(f.drone_id, f.window_end, strict=True))
    }
    feats = f[list(FEATURE_NAMES)].to_numpy()
    matched = 0
    for s in scored:
        # The builder restarts windowing after a >2 s silence; the live engine keeps closing
        # windows for 1 s after the last message. Those trailing windows have no dataset row.
        i = ref.get((s.window.drone_id, round(s.window.window_end, 1)))
        if i is None:
            continue
        matched += 1
        np.testing.assert_array_equal([s.window.features[n] for n in FEATURE_NAMES], feats[i])
    assert matched > 0.95 * len(f)


def test_alerts_match_the_contract(mini_run) -> None:  # type: ignore[no-untyped-def]
    alerts, _ = mini_run
    assert alerts
    for a in alerts:
        validate("alert", a.to_json_dict())
        assert a.status.value == "open"
        assert a.model_version.startswith(("xgb-", "iforest-", "rule-"))
        if a.model_version.startswith("rule-"):
            assert a.shap_top_features == []


def test_every_attack_run_is_alerted_and_normal_sessions_are_quiet(mini_run, mini_labels) -> None:  # type: ignore[no-untyped-def]
    alerts, _ = mini_run
    intervals = pair_labels(mini_labels)

    def during(a: Alert) -> bool:
        return any(
            iv.target == a.drone_id and iv.start - 1 <= a.ts <= iv.end + 6 for iv in intervals
        )

    first = {a.alert_id: a for a in reversed(alerts)}  # first publication of each alert
    alerted_runs = {
        iv.run_id
        for iv in intervals
        for a in first.values()
        if a.drone_id == iv.target and iv.start - 1 <= a.ts <= iv.end + 1
    }
    assert alerted_runs == {iv.run_id for iv in intervals}
    false = [a for a in first.values() if not during(a)]
    assert len(false) <= 2  # mini model; the full-data false-alarm rate is in docs/evaluation.md


def test_alert_ids_are_reproducible(mini_bundle: ModelBundle, mini_messages: list[Msg]) -> None:
    part = mini_messages[: len(mini_messages) // 3]
    a, _ = _run(mini_bundle, part)
    b, _ = _run(mini_bundle, part)
    assert [x.alert_id for x in a] == [x.alert_id for x in b]


def test_thresholds_come_from_config_when_set(mini_bundle: ModelBundle) -> None:
    eng = InferenceEngine(mini_bundle, dataclasses.replace(MINI_CFG, xgb_threshold=0.42))
    assert eng.thresholds == {"xgb": 0.42, "iforest": mini_bundle.thresholds["iforest"]}


def test_fast_path_alert_comes_from_the_first_message(mini_bundle: ModelBundle) -> None:
    eng = InferenceEngine(mini_bundle, MINI_CFG)
    for k in range(10):
        assert eng.process(msg(100.0 + k * 0.03, sys_id=1, port=14580, msg_type="ATTITUDE")) == []
    out = eng.process(
        msg(
            100.31,
            sys_id=42,
            port=EVIL,
            msg_type="COMMAND_LONG",
            payload={"command": 400},
        )
    )
    assert len(out) == 1
    a = out[0]
    assert (a.attack_type, a.model_version, a.ts) == (
        AttackType.COMMAND_INJECTION,
        "rule-unknown_sysid_command",
        100.31,
    )
    assert a.affected_components == ["cmp_fc"]


def _hit(
    book: AlertBook, ts: float, port: int = EVIL, atype: AttackType = AttackType.REPLAY
) -> list[Alert]:
    m = msg(ts, sys_id=1, port=port)
    return book.hit(
        ts=ts,
        drone_id=1,
        attack_type=atype,
        endpoint=("127.0.0.1", port),
        score=0.9,
        evidence=[m],
        shap=[["seq_repeat_count", 1.2]],
        model_version="xgb-x",
    )


def test_dedup_one_alert_per_key_with_growing_evidence() -> None:
    book = AlertBook(dedup_window_s=10, update_interval_s=2, max_evidence=5)
    first = _hit(book, 1.0)
    assert len(first) == 1
    updates = [a for t in np.arange(1.1, 4.0, 0.1) for a in _hit(book, float(t))]
    assert {a.alert_id for a in updates} == {first[0].alert_id}  # same alert, re-published
    assert 1 <= len(updates) <= 2  # at most every update_interval_s
    assert len(updates[-1].evidence_msg_ids) == 5  # capped at max_evidence
    other = _hit(book, 4.0, port=EVIL + 1)  # another attacker endpoint: another alert
    assert other[0].alert_id != first[0].alert_id
    assert _hit(book, 4.1, atype=AttackType.FLOODING)[0].alert_id != first[0].alert_id
    later = _hit(book, 20.0)  # silence > dedup window: new incident
    assert later[0].alert_id != first[0].alert_id


def test_a_long_silence_is_skipped_not_stepped_through(
    mini_bundle: ModelBundle,
) -> None:
    eng = InferenceEngine(mini_bundle, MINI_CFG)
    eng.process(msg(100.0, sys_id=1, port=14580, msg_type="ATTITUDE"))
    eng.process(msg(100.05, sys_id=1, port=14580, msg_type="ATTITUDE"))
    eng.advance(100.0 + 365 * 86400)  # e.g. replaying last year's recording: returns at once
    assert eng.stats["windows_scored"] == 11  # windows ending 100.0 .. 101.0 hold a message
    assert eng.next_end is not None
    assert eng.next_end > 100.0 + 365 * 86400
