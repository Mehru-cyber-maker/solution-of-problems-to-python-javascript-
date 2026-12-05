"""FR-26 / US-A4: detection thresholds and fast-path rules come from the admin settings
(``mav:settings``, ADR-0008) and take effect without a restart."""

from __future__ import annotations

import dataclasses
import uuid
from typing import Any

import fakeredis
import numpy as np
import pytest
from tests.conftest import MINI_CFG, msg

from dronenet_common import AttackType, DetectionSettings, streams
from ml.bundle import NORMAL_INDEX, ModelBundle, decide
from ml.dataset import CLASSES
from ml.engine import InferenceEngine
from ml.io import Msg
from ml.rules import RULE_NAMES, FastPathRules
from ml.service import Service

EVIL = 14999
ATTACK_TYPES = [t.value for t in AttackType if t is not AttackType.NORMAL]


def settings(
    *,
    xgb: float | None = None,
    iforest: float | None = None,
    per_type: dict[str, float] | None = None,
    rules: dict[str, bool] | None = None,
) -> DetectionSettings:
    return DetectionSettings.model_validate(
        {
            "schema_version": 1,
            "settings_id": str(uuid.uuid4()),
            "ts": 1_796_400_000.0,
            "xgb_threshold": xgb,
            "iforest_threshold": iforest,
            "attack_thresholds": {t: (per_type or {}).get(t) for t in ATTACK_TYPES},
            "rules": dict.fromkeys(RULE_NAMES, True) | (rules or {}),
        }
    )


def _row(normal: float, **attack: float) -> np.ndarray:
    p = np.zeros(len(CLASSES))
    p[NORMAL_INDEX] = normal
    for name, v in attack.items():
        p[CLASSES.index(name)] = v
    return p


# ── the decision policy ──────────────────────────────────────────────────────────────────────────
def test_the_predicted_types_threshold_applies() -> None:
    row = _row(0.3, replay=0.6, flooding=0.1)  # P(attack) = 0.7, predicted type replay
    th = {"xgb": 0.9, "iforest": 0.99}
    assert decide(row, 0.1, th) is None  # global threshold not reached
    d = decide(row, 0.1, th, {"replay": 0.65})
    assert d is not None
    assert (d.attack_type.value, d.source) == ("replay", "xgb")
    assert decide(row, 0.1, th, {"flooding": 0.1}) is None  # only the predicted type counts
    assert (
        decide(_row(0.1, replay=0.9), 0.1, {"xgb": 0.5, "iforest": 0.99}, {"replay": 0.95}) is None
    )


def test_iforest_threshold_is_still_global() -> None:
    row = _row(0.9, gps_tampering=0.1)
    th = {"xgb": 0.5, "iforest": 0.8}
    d = decide(row, 0.85, th, {"gps_tampering": 0.99})
    assert d is not None
    assert d.source == "iforest"


# ── the engine: precedence and live swap ─────────────────────────────────────────────────────────
def test_precedence_is_settings_then_environment_then_bundle(mini_bundle: ModelBundle) -> None:
    eng = InferenceEngine(mini_bundle, dataclasses.replace(MINI_CFG, xgb_threshold=0.42))
    bundle_if = mini_bundle.thresholds["iforest"]
    assert eng.thresholds == {"xgb": 0.42, "iforest": bundle_if}  # env, then bundle
    eng.apply_settings(settings(xgb=0.7, per_type={"replay": 0.8}))
    assert eng.thresholds == {"xgb": 0.7, "iforest": bundle_if}
    assert eng.attack_thresholds == {"replay": 0.8}
    eng.apply_settings(settings(iforest=0.66))  # xgb not set in the snapshot: env again
    assert eng.thresholds == {"xgb": 0.42, "iforest": 0.66}
    assert eng.attack_thresholds == {}
    eng.apply_settings(None)
    assert eng.thresholds == {"xgb": 0.42, "iforest": bundle_if}
    assert eng.active_settings()["settings_id"] is None


def _attack(t: float, port: int) -> Msg:
    return msg(t, sys_id=42, port=port, msg_type="COMMAND_LONG", payload={"command": 400})


def test_rule_switches_apply_from_the_next_message(mini_bundle: ModelBundle) -> None:
    eng = InferenceEngine(mini_bundle, MINI_CFG)
    eng.apply_settings(settings(rules={"unknown_sysid_command": False}))
    assert eng.process(_attack(100.0, EVIL)) == []
    eng.apply_settings(settings())
    out = eng.process(_attack(100.05, EVIL + 1))
    # Only the rule alerts matter here: the window ending at 100.0 (closed by this message) may
    # also be scored by the model, independently of the rule switches.
    rules = [a.model_version for a in out if a.model_version.startswith("rule-")]
    assert rules == ["rule-unknown_sysid_command"]


def test_switched_off_rule_keeps_its_history() -> None:
    r = FastPathRules(MINI_CFG.known_sys_ids, MINI_CFG.known_endpoints, MINI_CFG.drone_sys_ids)
    r.enabled["sysid_two_endpoints"] = False
    hits = []
    for k in range(3):
        t = 10.0 + k * 0.2
        hits += r.check(msg(t, sys_id=255, comp_id=190, port=14550))
        hits += r.check(msg(t + 0.1, sys_id=255, comp_id=190, port=EVIL))
    assert hits == []
    r.enabled["sysid_two_endpoints"] = True
    hits = r.check(msg(10.7, sys_id=255, comp_id=190, port=14550))
    assert [h.rule for h in hits] == ["sysid_two_endpoints"]  # fires at once, no warm-up


def test_raising_thresholds_live_silences_the_model(
    mini_bundle: ModelBundle, mini_messages: list[Msg]
) -> None:
    """Same traffic, same engine: alerts before the change, none (model or rule) after it."""
    part = mini_messages[:9000]  # includes the first attack runs
    half = len(part) // 2
    eng = InferenceEngine(mini_bundle, MINI_CFG)
    before = [a for m in part[:half] for a in eng.process(m)]
    assert before
    eng.apply_settings(
        settings(
            xgb=1.0,
            iforest=1.0,
            per_type=dict.fromkeys(ATTACK_TYPES, 1.0),
            rules=dict.fromkeys(RULE_NAMES, False),
        )
    )
    eng.book.flush(float("inf"))  # close the incidents that were open before the change
    after = [a for m in part[half:] for a in eng.process(m)]
    after += eng.advance(part[-1].ts + 30.0)
    new = {a.alert_id for a in after} - {a.alert_id for a in before}
    assert new == set()


# ── the service: following mav:settings ──────────────────────────────────────────────────────────
@pytest.fixture
def svc(mini_bundle: ModelBundle) -> Service:
    cfg = dataclasses.replace(MINI_CFG, block_ms=1, metrics_port=0, settings_poll_s=0.5)
    s = Service(cfg, fakeredis.FakeRedis(), mini_bundle)
    s.metrics.redis_up = True
    return s


def _publish(svc: Service, s: DetectionSettings | dict[str, Any]) -> None:
    fields = streams.encode_entry(s) if isinstance(s, DetectionSettings) else {"data": str(s)}
    svc.r.xadd(streams.SETTINGS, fields)


def test_service_applies_new_snapshots_without_a_restart(svc: Service) -> None:
    assert svc.poll_settings(now=0.0) is False  # nothing published yet
    s1 = settings(xgb=0.77, per_type={"flooding": 0.6}, rules={"sysid_two_endpoints": False})
    _publish(svc, s1)
    assert svc.poll_settings(now=0.1) is False  # not yet due (poll interval)
    assert svc.poll_settings(now=0.6) is True
    assert svc.engine.thresholds["xgb"] == 0.77
    assert svc.engine.rules.enabled["sysid_two_endpoints"] is False
    assert svc.poll_settings(now=1.2) is False  # same entry: nothing to do
    text = svc.metrics.render(svc.engine.stats)
    assert 'ml_threshold{name="xgb"} 0.77' in text
    assert 'ml_attack_threshold{attack_type="flooding"} 0.6' in text
    assert 'ml_rule_enabled{rule="sysid_two_endpoints"} 0' in text
    assert f'ml_settings_info{{settings_id="{s1.settings_id}"}} 1' in text
    assert "ml_settings_applied_total 1" in text

    s2 = settings(xgb=0.8)
    _publish(svc, s2)
    assert svc.poll_settings(now=1.8) is True
    assert svc.engine.settings_id == str(s2.settings_id)
    assert svc.engine.rules.enabled["sysid_two_endpoints"] is True


def test_an_invalid_snapshot_is_ignored_and_the_settings_in_force_stay(svc: Service) -> None:
    good = settings(xgb=0.66)
    _publish(svc, good)
    assert svc.poll_settings(now=0.0) is True
    _publish(svc, {"schema_version": 1, "xgb_threshold": 5})
    assert svc.poll_settings(now=1.0) is False
    assert svc.engine.settings_id == str(good.settings_id)
    assert svc.metrics.counters["settings_invalid"] == 1
    assert svc.poll_settings(now=2.0) is False  # the bad entry is not re-read every poll
    assert svc.metrics.counters["settings_invalid"] == 1


def test_first_poll_skips_back_over_a_bad_entry(mini_bundle: ModelBundle) -> None:
    r = fakeredis.FakeRedis()
    good = settings(iforest=0.7)
    r.xadd(streams.SETTINGS, streams.encode_entry(good))
    r.xadd(streams.SETTINGS, {"data": "{broken"})
    svc = Service(dataclasses.replace(MINI_CFG, metrics_port=0), r, mini_bundle)
    assert svc.poll_settings(now=0.0) is True  # a restart still finds the last good snapshot
    assert svc.engine.thresholds["iforest"] == 0.7


def test_run_once_polls_settings_before_reading_messages(svc: Service) -> None:
    svc.r.xgroup_create(streams.MESSAGES, svc.cfg.consumer_group, id="0", mkstream=True)
    _publish(svc, settings(rules={"unknown_sysid_command": False}))
    svc.run_once(">")
    assert svc.engine.rules.enabled["unknown_sysid_command"] is False
