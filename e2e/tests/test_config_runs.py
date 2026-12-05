"""Configuration and the run plan: the plan must stay inside the simulator's safety rules."""

from __future__ import annotations

import pytest

from attacks.dataset import PARAM_SETS
from attacks.guard import check_target
from dronenet_common import AttackType
from e2e.config import ATTACK_TYPES, E2eConfig, Topology
from e2e.runs import ATTACKER_SYS_BASE, plan_runs
from e2e.traffic import LegitTraffic, _src_sys_id, attack_config


def test_quick_and_env_overrides() -> None:
    quick = E2eConfig.from_env({}, quick=True)
    assert (quick.runs_per_type, quick.normal_min, quick.load_s, quick.quick) == (
        3,
        2.0,
        10.0,
        True,
    )
    full = E2eConfig.from_env({"E2E_RUNS": "5", "E2E_NORMAL_MIN": "1.5", "E2E_KEEP": "yes"})
    assert (full.runs_per_type, full.normal_min, full.keep) == (5, 1.5, True)
    assert full.database_url == ""
    assert (
        E2eConfig.from_env({"TEST_DATABASE_URL": "postgresql://x"}).database_url == "postgresql://x"
    )


@pytest.mark.parametrize(
    "env", [{"E2E_RUNS": "0"}, {"E2E_NORMAL_MIN": "-1"}, {"E2E_TARGET": "k8s"}]
)
def test_invalid_configuration_is_refused(env: dict[str, str]) -> None:
    with pytest.raises(ValueError, match=r"E2E_|k8s"):
        E2eConfig.from_env(env)


def test_topology_matches_the_sensor_defaults() -> None:
    env = Topology().env()
    assert env["SENSOR_LISTEN_BASE_PORT"] == "14540"
    assert env["SENSOR_GCS_PORT"] == "14550"
    assert Topology().drone_sys_ids == [1, 2, 3]


def test_plan_interleaves_types_and_gives_every_run_its_own_endpoint() -> None:
    cfg = E2eConfig(runs_per_type=4)
    runs = plan_runs(cfg)
    assert len(runs) == 4 * len(ATTACK_TYPES)
    assert [r.attack_type for r in runs[: len(ATTACK_TYPES)]] == list(ATTACK_TYPES)
    assert len({r.attacker_port for r in runs}) == len(runs)
    assert {r.target_sys_id for r in runs} == {1, 2, 3}
    for r in runs:
        assert r.param_set == r.repeat % len(PARAM_SETS[AttackType(r.attack_type)])
        assert r.attacker_sys_id == ATTACKER_SYS_BASE + r.param_set
        sc = r.scenario(cfg.attack_s)  # validates against the simulator's schema
        assert sc.normal_prelude_s == 0
        assert sc.phases[0].duration_s == cfg.attack_s
    # offsets keep resilience/load runs away from the attack runs' ports
    other = plan_runs(cfg, port_offset=5000)
    assert not {r.attacker_port for r in runs} & {r.attacker_port for r in other}


def test_rate_override_reaches_the_scenario() -> None:
    run = plan_runs(E2eConfig(runs_per_type=1, attack_types=("flooding",)))[0]
    from dataclasses import replace

    assert replace(run, rate_hz=1200.0).scenario(30).phases[0].rate_hz == 1200.0


def test_attack_config_targets_localhost_only() -> None:
    cfg = attack_config(Topology(), "redis://unused", max_rate_hz=1500)
    assert cfg.max_rate_hz == 1500
    assert all(a.startswith("127.") for a in check_target(cfg.host) if ":" not in a)


def test_legitimate_frames_are_routed_like_px4_and_the_gcs() -> None:
    from attacks.config import Role
    from attacks.normal import ScheduledSend

    t = LegitTraffic(Topology(), 1.0)
    drone = ScheduledSend(0.0, Role.AS_DRONE, 2, b"x", "")
    gcs = ScheduledSend(0.0, Role.AS_GCS, 3, b"x", "")
    assert t._route(drone) == (14581, 14541)
    assert t._route(gcs) == (14550, 14562)


def test_src_sys_id_reads_mavlink_1_and_2_headers() -> None:
    assert _src_sys_id(bytes([0xFD, 9, 0, 0, 7, 42, 1])) == 42
    assert _src_sys_id(bytes([0xFE, 9, 7, 255, 1])) == 255
    assert _src_sys_id(b"\x00junk") == -1


def test_live_llm_is_a_small_sample_and_needs_a_key() -> None:
    from e2e.stack import StackError, llm_env

    cfg = E2eConfig.from_env({"E2E_LLM": "live"})
    assert (cfg.runs_per_type, cfg.normal_min, cfg.load_s) == (1, 0.0, 0.0)
    with pytest.raises(StackError, match="ANTHROPIC_API_KEY"):
        llm_env(cfg, {})
    env = llm_env(cfg, {"ANTHROPIC_API_KEY": "k", "ANTHROPIC_MODEL": "m", "OTHER": "x"})
    assert env == {
        "LLM_PROVIDER": "anthropic",
        "LLM_FALLBACK": "none",
        "ANTHROPIC_API_KEY": "k",
        "ANTHROPIC_MODEL": "m",
    }
    assert llm_env(E2eConfig(), {"ANTHROPIC_API_KEY": "k"}) == {
        "LLM_PROVIDER": "reference",
        "LLM_FALLBACK": "none",
    }
    with pytest.raises(ValueError, match="E2E_LLM"):
        E2eConfig.from_env({"E2E_LLM": "gpt"})
