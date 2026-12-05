"""Command line: ``python -m attacks run <scenario.yaml>`` and ``python -m attacks dataset``.

``run`` plays one scenario; ``dataset`` plays the full matrix for Phase 3c. ``--dry-run`` prints the
plan and sends nothing (and writes no labels). Every run is confined by the localhost guard and the
rate/duration caps, and stops cleanly on Ctrl-C with end labels written.

``--prelude`` (default ``ATTACK_PRELUDE_MODE``, else ``auto``) chooses how the normal prelude is
made: ``live`` waits while real PX4 SITL + GCS traffic flows, ``synthetic`` generates it from the
drone/GCS ports, ``auto`` picks ``live`` when those ports are already held.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

from attacks.config import AttackConfig, PreludeMode
from attacks.dataset import build_scenarios, dataset_hash
from attacks.guard import TargetNotAllowedError
from attacks.runner import PreludePortsInUseError, ScenarioRunner, install_kill_switch
from attacks.scenarios import Scenario, load_scenario
from attacks.sender import DryRunSender, UdpSender
from dronenet_common.logs import setup_logging


def _make_runner(cfg: AttackConfig, dry_run: bool) -> tuple[ScenarioRunner, Any]:
    if dry_run:
        return ScenarioRunner(cfg, None, DryRunSender(), dry_run=True), None
    from redis import Redis

    redis = Redis.from_url(cfg.redis_url)
    runner = ScenarioRunner(cfg, redis, UdpSender(cfg.host, extra_cidrs=cfg.extra_allowed_cidr))
    install_kill_switch(runner)
    return runner, redis


def _play(runner: ScenarioRunner, scenario: Scenario) -> dict[str, Any]:
    try:
        return runner.run(scenario).to_dict()
    finally:
        runner.sender.close()


def _run(cfg: AttackConfig, args: argparse.Namespace) -> int:
    scenario = load_scenario(args.scenario)
    runner, redis = _make_runner(cfg, args.dry_run)
    try:
        stats = _play(runner, scenario)
    finally:
        if redis is not None:
            redis.close()
    print(json.dumps(stats, indent=2))
    return 0


def _dataset(cfg: AttackConfig, args: argparse.Namespace) -> int:
    seeds = [int(s) for s in args.seeds.split(",") if s.strip()]
    scenarios = build_scenarios(cfg, seeds, normal_prelude_s=args.normal_s, attack_s=args.attack_s)
    digest = dataset_hash(scenarios)
    print(f"matrix: {len(scenarios)} scenarios ({len(seeds)} seeds), dataset_hash={digest}")
    if args.dry_run:
        runner, _ = _make_runner(cfg, dry_run=True)
        for scenario in scenarios[:2]:
            print(f"\n=== {scenario.scenario_id} ===")
            runner.run(scenario)
        print(f"\n[dry-run] would run {len(scenarios)} scenarios")
        return 0

    runner, redis = _make_runner(cfg, dry_run=False)
    runs: list[dict[str, Any]] = []
    try:
        for i, scenario in enumerate(scenarios, 1):
            print(f"[{i}/{len(scenarios)}] {scenario.scenario_id}", file=sys.stderr)
            runs.append(runner.run(scenario).to_dict())
            if runner.stop.is_set():
                break
    finally:
        runner.sender.close()
        if redis is not None:
            redis.close()
    manifest = {"dataset_hash": digest, "seeds": seeds, "scenarios": len(scenarios), "runs": runs}
    if args.out:
        Path(args.out).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        print(f"wrote manifest to {args.out}")
    else:
        print(json.dumps(manifest, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    setup_logging("attacks", os.environ.get("LOG_LEVEL", "INFO"))
    parser = argparse.ArgumentParser(prog="attacks", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="play one scenario YAML file")
    run_p.add_argument("scenario", help="path to a scenario YAML file")
    run_p.add_argument("--dry-run", action="store_true", help="print the plan, send nothing")

    ds_p = sub.add_parser("dataset", help="play the full attack x param x seed matrix (Phase 3c)")
    ds_p.add_argument("--seeds", default="1,2,3", help="comma-separated seeds (default 1,2,3)")
    ds_p.add_argument("--normal-s", type=float, default=5.0, help="normal prelude per scenario (s)")
    ds_p.add_argument(
        "--attack-s", type=float, default=10.0, help="attack phase length per scenario (s)"
    )
    ds_p.add_argument("--out", type=Path, default=None, help="write the run manifest JSON here")
    ds_p.add_argument(
        "--dry-run", action="store_true", help="print the matrix and a sample, send nothing"
    )

    for p in (run_p, ds_p):
        p.add_argument(
            "--prelude",
            choices=[m.value for m in PreludeMode],
            default=None,
            help="normal prelude: live (real SITL), synthetic, or auto (default; "
            "env ATTACK_PRELUDE_MODE)",
        )

    args = parser.parse_args(argv)
    cfg = AttackConfig.from_env()
    if args.prelude:
        cfg = replace(cfg, prelude_mode=PreludeMode(args.prelude))
    try:
        if args.command == "run":
            return _run(cfg, args)
        return _dataset(cfg, args)
    except (TargetNotAllowedError, PreludePortsInUseError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
