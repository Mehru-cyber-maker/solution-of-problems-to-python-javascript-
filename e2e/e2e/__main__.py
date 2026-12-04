"""``python -m e2e run [--quick]``: the full-stack evaluation (``make e2e`` / ``make e2e-quick``).

Exit code 0 when every target with a measurement is met, 1 when any is not, 2 when the run itself
could not be carried out (the stack did not start, ...). Results are always written.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import secrets
import subprocess
import sys
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from e2e import report
from e2e.collect import collect
from e2e.config import ROOT, E2eConfig
from e2e.phases import FullRun
from e2e.repro import reproduce
from e2e.stack import StackError, make_stack

log = logging.getLogger("e2e")


def git_commit() -> str:
    def git(*args: str) -> str:
        return subprocess.run(  # noqa: S603 - fixed git binary and arguments
            ["git", *args], cwd=ROOT, capture_output=True, text=True, check=True  # noqa: S607
        ).stdout.strip()

    try:
        sha = git("rev-parse", "--short=12", "HEAD")
        dirty = bool(git("status", "--porcelain", "--untracked-files=no"))
        return sha + ("-dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _model_version(res: dict[str, Any]) -> str:
    for key in res.get("ml_metrics", {}):
        if key.startswith("ml_model_info{"):
            return key.split('model_version="', 1)[1].split('"', 1)[0]
    return "unknown"


def run(cfg: E2eConfig, *, repro: bool, write_report: bool) -> int:
    started = datetime.now(UTC)
    commit = git_commit()  # the code under test: read before anything can change the tree
    run_id = f"e2e-{started:%Y%m%dT%H%M%SZ}-{secrets.token_hex(2)}"
    run_dir = cfg.work_dir / run_id
    log.info(
        "run %s: %d runs per type, %g min normal flight, about %.0f min of traffic",
        run_id,
        cfg.runs_per_type,
        cfg.normal_min,
        cfg.planned_s() / 60,
    )
    t0 = time.time()
    stack = make_stack(cfg, run_dir)
    try:
        stack.start()
        with FullRun(cfg, stack, run_dir) as full:
            full.run()
            res = collect(full)
    except StackError as exc:
        log.error("the stack could not run: %s", exc)
        return 2
    finally:
        stack.close()
    if repro:
        log.info("ML reproduction: rebuilding the dataset, retraining and re-evaluating")
        res["repro"] = reproduce(run_dir / "repro", cfg.model_dir / "evaluation.json")
    else:
        res["repro"] = {"skipped": True}
    results_file = cfg.results_dir / f"{run_id}.json"
    res["meta"] = {
        "run_id": run_id,
        "commit": commit,
        "started_utc": started.strftime("%Y-%m-%d %H:%M"),
        "duration_s": time.time() - t0,
        "quick": cfg.quick,
        "target": cfg.target.value,
        "llm_provider": "anthropic" if cfg.llm == "live" else "reference",
        "model_version": _model_version(res),
        "drones": cfg.topology.drones,
        "runs_per_type": cfg.runs_per_type,
        "normal_min": cfg.normal_min,
        "attack_types": list(cfg.attack_types),
        "stack": stack.describe(),
        "results_file": (
            str(results_file.relative_to(ROOT))
            if results_file.is_relative_to(ROOT)
            else str(results_file)
        ),
    }
    report.write_results(res, results_file)
    if write_report and cfg.report is not None:
        figure = report.latency_figure(res["runs"], cfg.figures_dir / "e2e_latency.png")
        report.write_section(cfg.report, report.render(res, figure, cfg.report))
        log.info("report section written to %s", cfg.report)
    return summarize(res, results_file)


def summarize(res: dict[str, Any], results_file: Path) -> int:
    run_id, quick = res["meta"]["run_id"], res["meta"]["quick"]
    verdicts = report.verdicts(res)
    width = max(len(v[0]) for v in verdicts)
    print(f"\nE2E {run_id} ({'quick' if quick else 'full'})  results: {results_file}")
    for rid, _target, measured, met in verdicts:
        mark = "n/a " if met is None else ("PASS" if met else "FAIL")
        print(f"  {mark}  {rid:<{width}}  {measured}")
    failed = [v[0] for v in verdicts if v[3] is False]
    if failed:
        print(f"\nnot met: {', '.join(failed)}")
    return 1 if failed else 0


def rerender(results_file: Path, target: Path | None) -> int:
    """Rewrite the report section and figure from a saved run (same run ID and commit)."""
    res = json.loads(results_file.read_text(encoding="utf-8"))
    cfg = E2eConfig()
    out = target or cfg.report
    figure = report.latency_figure(res["runs"], cfg.figures_dir / "e2e_latency.png")
    if out is not None:
        report.write_section(out, report.render(res, figure, out))
    return summarize(res, results_file)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m e2e")
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run the full-stack evaluation")
    r.add_argument("--quick", action="store_true", help="3 runs per type, 2 min normal flight")
    r.add_argument(
        "--repro",
        choices=("auto", "yes", "no"),
        default=os.environ.get("E2E_REPRO", "auto"),
        help="rebuild dataset, retrain, re-evaluate (auto: full runs only)",
    )
    r.add_argument("--no-report", action="store_true", help="do not touch docs/evaluation.md")
    r.add_argument("--report", type=Path, help="write the section to this file instead")
    rr = sub.add_parser("report", help="re-render the section and figure from a results JSON")
    rr.add_argument("results", type=Path)
    rr.add_argument("--report", type=Path, help="default: docs/evaluation.md")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    for noisy in ("httpx", "attacks", "websockets"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if args.cmd == "report":
        return rerender(args.results, args.report)
    try:
        cfg = E2eConfig.from_env(quick=args.quick)
    except ValueError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    if args.report is not None:
        cfg = replace(cfg, report=args.report)
    repro = args.repro == "yes" or (args.repro == "auto" and not cfg.quick)
    # A live-LLM sample is too small to replace the reference section: results JSON only, unless
    # a report file is named explicitly.
    write = not args.no_report and (cfg.llm != "live" or args.report is not None)
    return run(cfg, repro=repro and cfg.llm != "live", write_report=write)


if __name__ == "__main__":
    sys.exit(main())
