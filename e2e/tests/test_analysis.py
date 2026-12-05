"""Attribution, latency and integrity arithmetic (pure functions)."""

from __future__ import annotations

import pytest

from e2e import analysis as an


def alert(
    aid: str, published: float, ports: set[int], atype: str, model: str = "xgb-1"
) -> an.AlertSeen:
    return an.AlertSeen(aid, published, published - 0.05, 1, atype, model, frozenset(ports))


RUN = an.RunWindow(index=0, attack_type="replay", attacker_port=15000, start=100.0, end=104.0)
OTHER = an.RunWindow(index=1, attack_type="flooding", attacker_port=15001, start=110.0, end=114.0)


def test_percentile_matches_numpy_linear_interpolation() -> None:
    xs = [1.0, 2.0, 3.0, 4.0, 10.0]
    assert an.percentile(xs, 50) == 3.0
    assert an.percentile(xs, 95) == pytest.approx(8.8)
    assert an.percentile([], 95) is None
    assert an.pcts([5.0])["p99"] == 5.0


def test_alert_goes_to_the_run_whose_attacker_is_in_the_evidence() -> None:
    a = alert("a", 100.2, {15000, 14580}, "replay")
    b = alert("b", 110.3, {15001}, "flooding")
    per_run, unattributed = an.attribute([a, b], [RUN, OTHER], gap_s=3.0)
    assert [x.alert_id for x in per_run[0]] == ["a"]
    assert [x.alert_id for x in per_run[1]] == ["b"]
    assert unattributed == []


def test_alert_on_legitimate_traffic_or_outside_the_run_is_unattributed() -> None:
    legit = alert("legit", 101.0, {14580}, "gps_tampering")
    late = alert("late", 140.0, {15000}, "replay")  # long after the run and its gap
    _, unattributed = an.attribute([legit, late], [RUN], gap_s=3.0)
    assert {x.alert_id for x in unattributed} == {"legit", "late"}


def test_probe_from_the_same_endpoint_gets_its_own_alerts() -> None:
    probe = an.RunWindow(
        index=100_001, attack_type="replay", attacker_port=15000, start=108.0, end=110.0
    )
    during_run = alert("run", 101.0, {15000}, "replay")
    during_probe = alert("probe", 108.5, {15000}, "replay")  # also within the run's gap window
    per_run, _ = an.attribute([during_run, during_probe], [RUN, probe], gap_s=3.0)
    assert [x.alert_id for x in per_run[0]] == ["run"]
    assert [x.alert_id for x in per_run[100_001]] == ["probe"]


def test_run_result_separates_any_correct_ml_and_websocket_latency() -> None:
    rule_wrong = alert("r", 100.05, {15000}, "telemetry_tampering", "rule-sysid_two_endpoints")
    rule_right = alert("c", 100.10, {15000}, "replay", "rule-sysid_two_endpoints")
    model = alert("m", 100.60, {15000}, "replay", "xgb-2026")
    res = an.run_result(RUN, [model, rule_right, rule_wrong], ws_first={"c": 100.25, "m": 100.65})
    assert res.first_type == "telemetry_tampering"
    assert res.first_any_ms == pytest.approx(50)
    assert res.first_correct_ms == pytest.approx(100)
    assert res.first_ml_ms == pytest.approx(600)
    assert res.ws_ms == pytest.approx(250)  # earliest arrival among correct-type alerts
    assert res.types_seen == ["replay", "telemetry_tampering"]


def test_a_run_without_alerts_is_a_miss() -> None:
    res = an.run_result(RUN, [], ws_first={})
    assert not res.detected_any
    assert not res.detected_correct
    s = an.summarize([res])
    assert s["overall"]["detected"] == 0
    assert s["per_type"]["replay"]["missed"] == [0]
    assert s["per_type"]["replay"]["first_correct_ms"]["p95"] is None


def test_first_publication_wins() -> None:
    firsts = an.first_publications([("a", 1.0, "x"), ("a", 2.0, "y"), ("b", 3.0, "z")])
    assert firsts == {"a": (1.0, "x"), "b": (3.0, "z")}


def test_false_alarms_count_only_normal_spans() -> None:
    alerts = [alert("in", 5.0, {14580}, "replay"), alert("out", 50.0, {14580}, "replay")]
    fa = an.false_alarms_per_hour(alerts, [(0.0, 36.0)])
    assert fa["alerts"] == 1
    assert fa["per_hour"] == pytest.approx(100.0)
    assert an.false_alarms_per_hour([], [])["per_hour"] is None


def test_stream_integrity_reports_missing_and_duplicates_only_for_stream_ids() -> None:
    res = an.stream_integrity(["1-0", "2-0", "2-0", "9-0"], ["1-0", "2-0", "3-0"])
    assert res["missing"] == 1
    assert res["missing_examples"] == ["3-0"]
    assert res["duplicates"] == 1
    assert res["db"] == 3  # 9-0 lies outside the compared stream range


def test_parse_prometheus_keeps_labels_and_skips_comments() -> None:
    text = (
        '# HELP x\nsensor_blocked_total 3\nml_window_inference_ms{quantile="0.95"} 2.5\n'
        "bad line x\n"
    )
    got = an.parse_prometheus(text)
    assert got == {"sensor_blocked_total": 3.0, 'ml_window_inference_ms{quantile="0.95"}': 2.5}


def test_frame_intervals() -> None:
    assert an.frame_intervals_ms([0.0, 0.1, 0.25]) == pytest.approx([100.0, 150.0])


def test_latency_from_the_attacks_signal_uses_first_malicious_ts() -> None:
    """ADR-0017: a replay's signal starts at its first repeated frame, not at the label start."""
    run = an.RunWindow(0, "replay", 15000, start=100.0, end=104.0, first_malicious=100.5)
    alert = an.AlertSeen(
        "a", 100.6, 100.6, 1, "replay", "rule-replayed_command", frozenset({15000})
    )
    res = an.run_result(run, [alert], {})
    assert res.first_correct_ms == pytest.approx(600)
    assert res.first_correct_signal_ms == pytest.approx(100)
    legacy = an.run_result(an.RunWindow(0, "replay", 15000, 100.0, 104.0), [alert], {})
    assert legacy.first_correct_signal_ms == pytest.approx(600)  # no field: from the start
    summary = an.summarize([res])["per_type"]["replay"]
    assert summary["first_correct_signal_ms"]["p95"] == pytest.approx(100)
