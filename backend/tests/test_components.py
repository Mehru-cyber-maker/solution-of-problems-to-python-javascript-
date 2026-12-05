"""Drone Anatomy API (ADR-0015): catalogue + live risk, metrics and SHAP from evaluation.json, and
the admin-only, DEMO_MODE-only "Run demo" for catalogued scenarios."""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import asyncpg
import pytest

from app.api.schemas import ComponentDetail, ComponentOut, ComponentShap, DemoRunOut
from app.components import risk_level
from app.config import BackendConfig
from app.demo import DemoRunner, ScenarioUnavailableError, child_env, resolve_scenario
from dronenet_common.catalogue import load_catalogue
from tests.blocking_support import audit_rows
from tests.conftest import Api, FakeClock, make_api, with_cfg
from tests.factories import fixture_messages, make_alert, persist

ROOT = Path(__file__).resolve().parents[2]
MSGS = fixture_messages(5)
CAT = load_catalogue()

EVALUATION: dict[str, Any] = {
    "model_version": "xgb-test-0001",
    "synthetic": True,
    "methods": {
        "policy": {
            "per_class": {
                "gps_tampering": {
                    "precision": 0.98,
                    "recall": 0.97,
                    "f1": 0.975,
                    "support": 600,
                    "roc_auc": 0.999,
                }
            }
        },
        "baseline": {"per_class": {"gps_tampering": {"f1": 0.81}}},
    },
    "latency_ms": {
        "policy": {
            "per_type": {"gps_tampering": {"detection_rate": 1.0, "p50_ms": 12.0, "p95_ms": 40.0}}
        }
    },
    "false_alarms": {"policy": {"per_hour": 0.0}},
    "shap_global": {
        "gps_tampering": {"gps_max_speed": 2.0, "unknown_sys_id_count": 1.0},
        "flooding": {"msg_rate": 3.0},
    },
}


@pytest.fixture
def model_dir(tmp_path: Path) -> Path:
    (tmp_path / "evaluation.json").write_text(json.dumps(EVALUATION))
    return tmp_path


@pytest.fixture
async def anatomy_api(cfg: BackendConfig, clock: FakeClock, model_dir: Path) -> AsyncIterator[Api]:
    c = with_cfg(cfg, ml_model_dir=str(model_dir), demo_mode=True, demo_repo_root=str(ROOT))
    async for a in make_api(c, clock):
        yield a


# ── catalogue + live risk ──────────────────────────────────────────────────────────────────
async def test_list_follows_the_catalogue_with_no_risk_when_quiet(
    anatomy_api: Api, analyst_h: dict[str, str]
) -> None:
    r = await anatomy_api.client.get("/api/components", headers=analyst_h)
    assert r.status_code == 200
    items = [ComponentOut.model_validate(i) for i in r.json()]
    assert [i.component.id for i in items] == list(CAT.ids)
    assert all(i.risk.score == 0 and i.risk.level == "none" for i in items)


async def test_live_risk_is_max_active_alert_score_times_severity_weight(
    anatomy_api: Api, analyst_h: dict[str, str]
) -> None:
    gps = make_alert(
        [MSGS[0][0]], attack_type="gps_tampering", score=0.9, affected_components=["cmp_gnss"]
    )
    weaker = make_alert(
        [MSGS[1][0]], attack_type="gps_tampering", score=0.5, affected_components=["cmp_gnss"]
    )
    closed = make_alert(
        [MSGS[2][0]],
        attack_type="gps_tampering",
        score=1.0,
        affected_components=["cmp_gnss"],
        status="resolved",
    )
    imu = make_alert(
        [MSGS[3][0]],
        attack_type="telemetry_tampering",
        score=0.6,
        affected_components=["cmp_imu", "cmp_unknown"],
        status="awaiting_approval",
    )
    await persist(anatomy_api.state, messages=MSGS, alerts=[gps, weaker, closed, imu])
    r = await anatomy_api.client.get("/api/components", headers=analyst_h)
    risk = {i["component"]["id"]: i["risk"] for i in r.json()}

    expected = 0.9 * CAT.severity_weight("cmp_gnss", "gps_tampering")
    assert risk["cmp_gnss"]["score"] == pytest.approx(expected, abs=1e-4)
    assert risk["cmp_gnss"]["level"] == risk_level(expected)
    assert risk["cmp_gnss"]["active_alerts"] == 2  # the resolved one does not count
    assert risk["cmp_gnss"]["top_alert_id"] == str(gps.alert_id)
    assert risk["cmp_gnss"]["top_attack_type"] == "gps_tampering"
    imu_expected = 0.6 * CAT.severity_weight("cmp_imu", "telemetry_tampering")
    assert risk["cmp_imu"]["score"] == pytest.approx(imu_expected, abs=1e-4)
    assert risk["cmp_fc"]["level"] == "none"


def test_risk_levels() -> None:
    assert [risk_level(x) for x in (0, 0.1, 0.4, 0.74, 0.75, 1)] == [
        "none",
        "low",
        "medium",
        "medium",
        "high",
        "high",
    ]


# ── detail: metrics only from evaluation.json ──────────────────────────────────────────────
async def test_detail_metrics_come_from_the_evaluation_file(
    anatomy_api: Api, analyst_h: dict[str, str]
) -> None:
    alert = make_alert([MSGS[0][0]], attack_type="gps_tampering", affected_components=["cmp_gnss"])
    await persist(anatomy_api.state, messages=MSGS, alerts=[alert])
    r = await anatomy_api.client.get("/api/components/cmp_gnss", headers=analyst_h)
    assert r.status_code == 200
    d = ComponentDetail.model_validate(r.json())
    assert d.component.id == "cmp_gnss"
    assert d.metrics.model_version == "xgb-test-0001"
    assert d.metrics.false_alarms_per_hour == 0.0
    [m] = [m for m in d.metrics.per_type if m.attack_type == "gps_tampering"]
    assert (m.precision, m.recall, m.f1, m.roc_auc, m.support) == (0.98, 0.97, 0.975, 0.999, 600)
    assert (m.baseline_f1, m.detection_rate, m.latency_p50_ms, m.latency_p95_ms) == (
        0.81,
        1.0,
        12.0,
        40.0,
    )
    assert [str(a.alert_id) for a in d.recent_alerts] == [str(alert.alert_id)]


async def test_without_an_evaluation_every_number_is_null(
    cfg: BackendConfig, clock: FakeClock, tmp_path: Path, users: Any
) -> None:
    async for api in make_api(with_cfg(cfg, ml_model_dir=str(tmp_path / "none")), clock):
        h = await api.headers(users.analyst_email)
        d = (await api.client.get("/api/components/cmp_imu", headers=h)).json()
        assert d["metrics"]["model_version"] is None
        assert d["metrics"]["per_type"]
        for m in d["metrics"]["per_type"]:
            assert {k for k, v in m.items() if v is not None} == {"attack_type"}
        shap = (await api.client.get("/api/components/cmp_imu/shap", headers=h)).json()
        assert shap["features"] == []
        assert shap["share"] == {}


async def test_unknown_component_is_404(anatomy_api: Api, analyst_h: dict[str, str]) -> None:
    for path in ("/api/components/cmp_nope", "/api/components/cmp_nope/shap"):
        assert (await anatomy_api.client.get(path, headers=analyst_h)).status_code == 404


async def test_shap_grouped_by_component(anatomy_api: Api, analyst_h: dict[str, str]) -> None:
    r = await anatomy_api.client.get("/api/components/cmp_gnss/shap", headers=analyst_h)
    s = ComponentShap.model_validate(r.json())
    assert s.model_version == "xgb-test-0001"
    # gps_tampering: gnss 2.0, telemetry 0.5, fc 0.5 -> gnss share 2/3
    assert s.share == {"gps_tampering": pytest.approx(0.6667, abs=1e-4)}
    assert [(f.feature, f.attack_type, f.value) for f in s.features] == [
        ("gps_max_speed", "gps_tampering", 2.0)
    ]
    assert s.by_component["flooding"] == {"cmp_telemetry": 3.0}


# ── demo ─────────────────────────────────────────────────────────────────────────────────────
async def test_demo_is_off_by_default(
    api: Api, admin_h: dict[str, str], pg: asyncpg.Connection
) -> None:
    for method, path in (
        ("GET", "/api/demo/scenarios"),
        ("GET", "/api/demo/runs/current"),
        ("POST", "/api/demo/scenarios/gps_tampering/run"),
    ):
        r = await api.client.request(method, path, headers=admin_h)
        assert r.status_code == 404, (method, path)
    assert await audit_rows(pg, "demo.run") == []


async def test_demo_scenarios_are_the_catalogues_simulated_threats(
    anatomy_api: Api, analyst_h: dict[str, str]
) -> None:
    r = await anatomy_api.client.get("/api/demo/scenarios", headers=analyst_h)
    ids = {s["scenario_id"] for s in r.json()}
    assert ids == set(CAT.scenarios())
    assert all((ROOT / s["scenario"]).is_file() for s in r.json())


async def test_analysts_cannot_run_a_demo(anatomy_api: Api, analyst_h: dict[str, str]) -> None:
    r = await anatomy_api.client.post("/api/demo/scenarios/gps_tampering/run", headers=analyst_h)
    assert r.status_code == 403


async def test_only_catalogued_scenarios_run(anatomy_api: Api, admin_h: dict[str, str]) -> None:
    for sid in ("not-catalogued", "..%2F..%2Fetc%2Fpasswd", "README"):
        r = await anatomy_api.client.post(f"/api/demo/scenarios/{sid}/run", headers=admin_h)
        assert r.status_code == 404, sid
    r = await anatomy_api.client.post(
        "/api/demo/scenarios/gps_tampering/run",
        headers=admin_h,
        json={"reason": "x", "rate_hz": 5000},  # no free-form parameters are accepted
    )
    assert r.status_code == 422


def _fake_runner(api: Api, seconds: float, code: int = 0) -> list[list[str]]:
    calls: list[list[str]] = []

    def argv(path: Path) -> list[str]:
        cmd = [sys.executable, "-c", f"import time, sys; time.sleep({seconds}); sys.exit({code})"]
        calls.append([str(path), *cmd])
        return cmd

    st = api.state
    st.demo = DemoRunner(st.cfg, st.sessions, st.clock, argv=argv)
    return calls


async def _finished(api: Api) -> dict[str, Any]:
    for _ in range(200):
        await asyncio.sleep(0.05)
        run = api.state.demo.current
        if run is not None and run.status != "running":
            return run.as_dict()  # type: ignore[no-any-return]
    raise AssertionError("demo run did not finish")


async def test_a_demo_run_is_audited_exclusive_and_finishes(
    anatomy_api: Api, admin_h: dict[str, str], pg: asyncpg.Connection
) -> None:
    calls = _fake_runner(anatomy_api, 0.5)
    url = "/api/demo/scenarios/gps_tampering/run"
    r = await anatomy_api.client.post(url, headers=admin_h, json={"reason": "viva demo"})
    assert r.status_code == 202, r.text
    run = DemoRunOut.model_validate(r.json())
    assert run.status == "running"
    assert calls[0][0] == str(ROOT / "scenarios" / "gps_tampering.yaml")

    busy = await anatomy_api.client.post("/api/demo/scenarios/replay/run", headers=admin_h)
    assert busy.status_code == 409
    cur = await anatomy_api.client.get("/api/demo/runs/current", headers=admin_h)
    assert cur.json()["run_id"] == str(run.run_id)

    done = await _finished(anatomy_api)
    assert done["status"] == "completed"
    assert done["exit_code"] == 0
    [start] = await audit_rows(pg, "demo.run")
    assert start["target_id"] == "gps_tampering"
    assert start["reason"] == "viva demo"
    [finish] = await audit_rows(pg, "demo.finish")
    assert finish["data"]["status"] == "completed"
    # The next run may start now.
    again = await anatomy_api.client.post("/api/demo/scenarios/replay/run", headers=admin_h)
    assert again.status_code == 202
    await _finished(anatomy_api)


async def test_a_demo_run_that_overruns_is_stopped(
    cfg: BackendConfig, clock: FakeClock, model_dir: Path, users: Any, pg: asyncpg.Connection
) -> None:
    c = with_cfg(cfg, demo_mode=True, demo_repo_root=str(ROOT), demo_timeout_s=0.3)
    async for api in make_api(c, clock):
        _fake_runner(api, 30)
        h = await api.headers(users.admin_email)
        r = await api.client.post("/api/demo/scenarios/replay/run", headers=h)
        assert r.status_code == 202
        done = await _finished(api)
        assert done["status"] == "timeout"
        [finish] = await audit_rows(pg, "demo.finish")
        assert finish["data"]["status"] == "timeout"


def test_child_environment_carries_no_backend_secrets(cfg: BackendConfig) -> None:
    env = {
        "PATH": "/usr/bin",
        "JWT_SECRET": "s",
        "DATABASE_URL": "postgresql://x",
        "MINIO_SECRET_KEY": "k",
        "ANTHROPIC_API_KEY": "a",
        "REDIS_URL": "redis://backend:pw@redis",
        "ATTACK_MAX_RATE_HZ": "50",
        "SENSOR_DRONES": "2",
    }
    out = child_env(with_cfg(cfg, demo_redis_url="redis://attacks:pw@redis"), env)
    assert out == {
        "PATH": "/usr/bin",
        "ATTACK_MAX_RATE_HZ": "50",
        "SENSOR_DRONES": "2",
        "REDIS_URL": "redis://attacks:pw@redis",
    }


def test_scenario_paths_stay_inside_the_scenarios_directory(cfg: BackendConfig) -> None:
    c = with_cfg(cfg, demo_repo_root=str(ROOT))
    assert resolve_scenario(c, "scenarios/replay.yaml") == ROOT / "scenarios" / "replay.yaml"
    for bad in ("scenarios/../Makefile", "scenarios/README.md", "scenarios/missing.yaml"):
        with pytest.raises(ScenarioUnavailableError):
            resolve_scenario(c, bad)
