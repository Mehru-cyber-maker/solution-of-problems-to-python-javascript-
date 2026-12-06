"""The demo driver's logic without a stack (the full run: ``make demo-smoke``, CI job ``demo``)."""

from __future__ import annotations

import io
import socket
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from e2e import demo as d
from e2e.config import E2eConfig, Topology


def _block(port: int, status: str = "active") -> dict[str, Any]:
    return {"status": status, "match": {"src_ip": "127.0.0.1", "src_port": port, "sys_id": 40}}


def test_attacker_port_skips_ports_with_an_active_block() -> None:
    assert d.pick_attacker_port([]) == d.DEMO_PORTS.start
    blocks = [_block(15900), _block(15901), _block(15902, status="expired")]
    assert d.pick_attacker_port(blocks) == 15902


def test_attacker_port_fails_when_every_demo_port_is_blocked() -> None:
    with pytest.raises(d.DemoError, match="--reset"):
        d.pick_attacker_port([_block(p) for p in range(15900, 15903)], range(15900, 15903))


def test_demo_ports_are_clear_of_the_e2e_and_compose_ports() -> None:
    cfg = E2eConfig()
    topo = cfg.topology
    used = {topo.gcs_port, *range(topo.listen_base_port, topo.listen_base_port + topo.drones)}
    used |= set(range(topo.gcs_side_base_port, topo.gcs_side_base_port + topo.drones))
    used |= set(range(topo.drone_base_port, topo.drone_base_port + topo.drones))
    e2e_attackers = range(cfg.first_attacker_port, cfg.first_attacker_port + 8 * 20 + 200)
    assert not used & set(d.DEMO_PORTS)
    assert not set(e2e_attackers) & set(d.DEMO_PORTS)


def test_demo_run_is_one_command_injection_scenario_on_localhost() -> None:
    run = d.demo_run(15907, seed=7001)
    scenario = run.scenario(4.0)
    assert run.attack_type == "command_injection"
    assert run.attacker_port == 15907
    assert scenario.phases[0].duration_s == 4.0
    assert scenario.phases[0].attacker.port == 15907


def test_total_sums_a_metric_over_its_label_sets() -> None:
    m = {"sensor_blocked_total": 2.0, 'sensor_x{a="1"}': 3.0, 'sensor_x{a="2"}': 4.0, "y": 1.0}
    assert d._total(m, "sensor_x") == 7.0
    assert d._total(m, "sensor_blocked_total") == 2.0
    assert d._total(m, "missing") == 0.0


def test_narrator_prints_a_timed_script_and_records_it() -> None:
    out = io.StringIO()
    n = d.Narrator(out=out)
    n.step(2, "Normal flight")
    n.fact("alerts during normal flight: 0")
    text = out.getvalue()
    assert "[00:00] step 2/8  Normal flight" in text
    assert "alerts during normal flight: 0" in text
    assert n.record == [
        {
            "step": 2,
            "title": "Normal flight",
            "at": "00:00",
            "facts": [text.split("\n")[-2].strip()],
        }
    ]


@pytest.mark.parametrize(
    "argv",
    [["--normal-s", "0"], ["--attack-s", "500"], ["--pace", "-1"], ["--stack", "kubernetes"]],
)
def test_arguments_are_bounded(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        d.parse_args(argv)


def test_defaults_are_the_presenter_mode_on_the_local_stack() -> None:
    a = d.parse_args([])
    assert (a.stack, a.auto, a.reset, a.pace, a.backend_port) == (None, False, False, 0.0, 8000)


def test_simulate_peers_is_off_by_default() -> None:
    assert d.parse_args([]).simulate_peers is False
    assert d.parse_args(["--stack", "compose", "--simulate-peers"]).simulate_peers is True


def _udp_held() -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    return s


def test_busy_udp_ports_names_the_ports_another_process_holds() -> None:
    held = _udp_held()
    try:
        port = held.getsockname()[1]
        free = [_udp_held() for _ in range(3)]
        bases = [f.getsockname()[1] for f in free]
        for f in free:
            f.close()
        # one drone: the GCS port is held, every other port is free
        topo = Topology(drones=1, gcs_port=port, listen_base_port=bases[0])
        topo = replace(topo, gcs_side_base_port=bases[1], drone_base_port=bases[2])
        cfg = replace(E2eConfig(), topology=topo)
        assert d.busy_udp_ports(cfg) == [port]
        # the sensor's own ports are only checked for the local stack
        cfg = replace(cfg, topology=replace(topo, gcs_port=bases[0], listen_base_port=port))
        assert d.busy_udp_ports(cfg) == [port]
        assert d.busy_udp_ports(cfg, sensor=False) == []
    finally:
        held.close()


def test_tcp_port_busy() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        assert d.tcp_port_busy(port)
    assert not d.tcp_port_busy(port)


# ── approval step ───────────────────────────────────────────────────────────────────────────────
def _demo(**kw: Any) -> d.Demo:
    stack = SimpleNamespace(
        backend_url="http://127.0.0.1:9",
        admin_email="admin@example.com",
        admin_password="unused",  # noqa: S106  # pragma: allowlist secret
        sensor_metrics_url="http://127.0.0.1:9",
        redis_url=lambda user: "redis://127.0.0.1:9/0",
    )
    demo = d.Demo(E2eConfig(), stack, d.Narrator(out=io.StringIO()), **kw)  # type: ignore[arg-type]
    return demo


def test_auto_approves_through_the_api_with_a_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    demo = _demo(auto=True)
    monkeypatch.setattr(demo, "get", lambda path, **_: {"decided_at": 1.0})
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(demo.api, "approve", lambda aid, reason: calls.append((aid, reason)))
    demo.approve({"id": "a-1"})
    assert calls == [("a-1", d.APPROVAL_REASON)]
    assert demo.result["approval"] == {"how": "auto"}


def test_presenter_mode_waits_for_the_web_ui(monkeypatch: pytest.MonkeyPatch) -> None:
    demo = _demo(stdin=None)  # no terminal: only the web UI can approve
    statuses = iter(["pending", "pending", "approved"])
    monkeypatch.setattr(
        demo, "get", lambda path, **_: {"status": next(statuses, "approved"), "decided_at": 1.0}
    )
    monkeypatch.setattr(demo.api, "approve", lambda *_: pytest.fail("must not approve itself"))
    monkeypatch.setattr(d.time, "sleep", lambda _s: None)
    demo.approve({"id": "a-2"})
    assert demo.result["approval"] == {"how": "web UI"}


def test_a_rejected_request_ends_the_demo(monkeypatch: pytest.MonkeyPatch) -> None:
    demo = _demo(stdin=None)
    monkeypatch.setattr(demo, "get", lambda path, **_: {"status": "rejected"})
    with pytest.raises(d.DemoError, match="rejected"):
        demo.approve({"id": "a-3"})


def test_enter_approves_with_the_typed_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    demo = _demo()
    pressed = SimpleNamespace(pressed=True, line="checked the evidence packets\n")
    monkeypatch.setattr(d, "Presenter", lambda _stdin: pressed)
    monkeypatch.setattr(demo, "get", lambda path, **_: {"decided_at": 1.0})
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(demo.api, "approve", lambda aid, reason: calls.append((aid, reason)))
    demo.approve({"id": "a-4"})
    assert calls == [("a-4", "checked the evidence packets")]
    assert demo.result["approval"] == {"how": "terminal"}


# ── reset ───────────────────────────────────────────────────────────────────────────────────────
def test_reset_removes_demo_work_dirs_only(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in ("demo-20261205T100000", "demo-20261205T110000", "e2e-20261205T190444Z-a4dd"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(d, "WORK_DIR", tmp_path)
    out = io.StringIO()
    assert d.reset(E2eConfig(), out) == 0  # no database URL: nothing else to clean
    assert sorted(p.name for p in tmp_path.iterdir()) == ["e2e-20261205T190444Z-a4dd"]
    assert "removed 2 demo work directories" in out.getvalue()
