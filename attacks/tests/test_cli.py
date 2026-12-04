"""CLI wiring (python -m attacks): run/dataset dry-runs, and guard refusal via the CLI."""

from __future__ import annotations

from pathlib import Path

import pytest

from attacks.__main__ import main

ROOT = Path(__file__).resolve().parents[2]
CMD_INJECTION = str(ROOT / "scenarios" / "command_injection.yaml")


def test_run_dry_run_prints_plan_and_succeeds(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", CMD_INJECTION, "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "[dry-run]" in out
    assert "command_injection" in out


def test_dataset_dry_run_reports_matrix_and_hash(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["dataset", "--dry-run", "--seeds", "1,2"]) == 0
    out = capsys.readouterr().out
    assert "dataset_hash=" in out
    assert "would run" in out


def test_run_refuses_a_non_local_target(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ATTACK_TARGET_HOST", "8.8.8.8")
    assert main(["run", CMD_INJECTION, "--dry-run"]) == 2
    assert "refused" in capsys.readouterr().err


def test_dataset_writes_a_manifest_in_dry_run_is_not_written(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # --dry-run never writes a manifest even if --out is given
    out = tmp_path / "m.json"
    assert main(["dataset", "--dry-run", "--seeds", "1", "--out", str(out)]) == 0
    assert not out.exists()


def test_run_with_a_forced_synthetic_prelude_refuses_ports_held_by_real_sitl(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as qgc:
        qgc.bind(("0.0.0.0", 0))  # noqa: S104 - stands in for QGroundControl on its port
        monkeypatch.setenv("SENSOR_GCS_PORT", str(qgc.getsockname()[1]))
        assert main(["run", CMD_INJECTION, "--dry-run", "--prelude", "synthetic"]) == 2
        assert "real PX4 SITL or a GCS" in capsys.readouterr().err
        # auto (the default) switches to a live prelude instead of failing
        assert main(["run", CMD_INJECTION, "--dry-run"]) == 0
        assert "normal prelude: live" in capsys.readouterr().out


def test_prelude_flag_rejects_unknown_modes(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["run", CMD_INJECTION, "--dry-run", "--prelude", "maybe"])
    assert "invalid choice" in capsys.readouterr().err
