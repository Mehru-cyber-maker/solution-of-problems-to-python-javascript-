"""Command line: ``python -m ml <command>``.

Commands:
  build-dataset  join messages + labels (files or Redis) into a windowed parquet + dataset card
  train          fit the models, save the bundle, log to MLflow and register the serving model
  evaluate       metrics on held-out runs, figures and docs/evaluation.md
  report         re-render docs/evaluation.md from the evaluation JSON
  serve          the inference service (mav:messages -> mav:alerts); the default command
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from ml.config import MlConfig, disable_outbound_telemetry

disable_outbound_telemetry()

log = logging.getLogger("ml")


def _cmd_build_dataset(args: argparse.Namespace, cfg: MlConfig) -> int:
    from ml.dataset import build_dataset, card_markdown, save_dataset
    from ml.io import (
        file_sha256,
        load_labels,
        load_labels_redis,
        load_messages,
        load_messages_redis,
    )

    if args.redis_url:
        import redis

        r = redis.Redis.from_url(args.redis_url)
        msgs, labels = load_messages_redis(r), load_labels_redis(r)
        source = {"kind": "redis", "synthetic": False}
    else:
        msgs, labels = load_messages(args.messages), load_labels(args.labels)
        spans: list[tuple[float, float]] = []
        source = {
            "kind": "files",
            "messages": Path(args.messages).name,
            "labels": Path(args.labels).name,
            "messages_sha256": file_sha256(args.messages),
            "labels_sha256": file_sha256(args.labels),
        }
        manifest = Path(args.messages).with_name("manifest.json")
        if manifest.exists():
            m = json.loads(manifest.read_text(encoding="utf-8"))
            source["synthetic"] = bool(m.get("synthetic", False))
            source["generator"] = m.get("generator")
            source["scenario_matrix_hash"] = m.get("scenario_matrix_hash")
            # ADR-0018: hard-case sessions are for training only (+1 s for late responses).
            spans = [
                (s["base"], s["base"] + s["duration"] + 1.0)
                for s in m.get("sessions", [])
                if s.get("train_only")
            ]
    ds = build_dataset(msgs, labels, cfg.feature_context(), source=source, train_only_spans=spans)
    save_dataset(ds, args.out)
    if args.card:
        Path(args.card).parent.mkdir(parents=True, exist_ok=True)
        Path(args.card).write_text(card_markdown(ds.card), encoding="utf-8")
    log.info(
        "dataset built",
        extra={"windows": len(ds.frame), "dataset_hash": ds.card["dataset_hash"]},
    )
    return 0


def _cmd_train(args: argparse.Namespace, cfg: MlConfig) -> int:
    from ml.bundle import META_FILE
    from ml.dataset import load_dataset
    from ml.split import assert_no_leakage, run_level_split
    from ml.train import TrainOptions, train

    ds = load_dataset(args.dataset)
    split = run_level_split(ds.frame)
    assert_no_leakage(ds.frame, split)
    bundle = train(ds, split, TrainOptions(seed=args.seed))
    out = bundle.save(args.out)
    log.info(
        "model trained",
        extra={"model_version": bundle.model_version, "thresholds": bundle.thresholds},
    )
    if not args.no_mlflow:
        from ml.tracking import log_training

        res = log_training(
            bundle,
            out,
            tracking_uri=args.tracking_uri or cfg.mlflow_tracking_uri,
            experiment=cfg.mlflow_experiment,
            registered_model=None if args.no_register else cfg.registered_model,
            dataset_card=ds.card,
        )
        meta = json.loads((out / META_FILE).read_text(encoding="utf-8"))
        meta["mlflow_run_id"] = res["run_id"]  # metadata is outside the hashed model file
        (out / META_FILE).write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        log.info("logged to mlflow", extra=res)
    return 0


def _cmd_evaluate(args: argparse.Namespace, cfg: MlConfig) -> int:
    from ml.bundle import ModelBundle
    from ml.dataset import load_dataset
    from ml.evaluate import evaluate, summary_metrics
    from ml.io import load_labels, load_messages
    from ml.report import write_report

    ds = load_dataset(args.dataset)
    bundle = ModelBundle.load(args.model)
    labels = load_labels(args.labels)
    msgs = load_messages(args.messages) if args.messages else None
    ctx = {
        "known_sys_ids": cfg.known_sys_ids,
        "known_endpoints": cfg.known_endpoints,
        "drone_sys_ids": cfg.drone_sys_ids,
    }
    root = Path(__file__).resolve().parents[2]
    res = evaluate(
        ds,
        bundle,
        labels,
        msgs=msgs,
        fast_path_ctx=ctx,
        figures=Path(args.figures) if args.figures else None,
        experiments=not args.no_experiments,
        root=root,
    )
    json_path = Path(args.json) if args.json else Path(args.model) / "evaluation.json"
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(res, indent=2, default=str) + "\n", encoding="utf-8")
    if args.report:
        report = Path(args.report)
        report.parent.mkdir(parents=True, exist_ok=True)
        write_report(res, report)
    if bundle.mlflow_run_id and not args.no_mlflow:
        import mlflow

        mlflow.set_tracking_uri(args.tracking_uri or cfg.mlflow_tracking_uri)
        with mlflow.start_run(run_id=bundle.mlflow_run_id):
            mlflow.log_metrics(summary_metrics(res))
            mlflow.log_artifact(str(json_path))
            if args.report:
                mlflow.log_artifact(args.report)
            for fig in res.get("figures", {}).values():
                mlflow.log_artifact(fig, artifact_path="figures")
    log.info(
        "evaluated",
        extra={k: v for k, v in summary_metrics(res).items() if "macro" in k},
    )
    return 0


def _cmd_report(args: argparse.Namespace, cfg: MlConfig) -> int:
    from ml.report import write_report

    res = json.loads(Path(args.json).read_text(encoding="utf-8"))
    report = Path(args.report)
    write_report(res, report)
    return 0


def _cmd_serve(args: argparse.Namespace, cfg: MlConfig) -> int:
    from ml.service import run_service

    return run_service(cfg)


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m ml", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="command")

    b = sub.add_parser("build-dataset", help="messages + labels -> windowed parquet + card")
    src = b.add_mutually_exclusive_group(required=True)
    src.add_argument("--messages", help="messages .jsonl(.gz)")
    src.add_argument("--redis-url", help="read mav:messages and mav:labels from Redis")
    b.add_argument("--labels", help="labels .jsonl (with --messages)")
    b.add_argument("--out", required=True, help="dataset .parquet")
    b.add_argument("--card", help="also write the dataset card as Markdown here")

    t = sub.add_parser("train", help="train, save the bundle, log + register in MLflow")
    t.add_argument("--dataset", required=True)
    t.add_argument("--out", required=True, help="bundle directory")
    t.add_argument("--seed", type=int, default=42)
    t.add_argument("--tracking-uri", help="default: MLFLOW_TRACKING_URI or local SQLite")
    t.add_argument("--no-mlflow", action="store_true")
    t.add_argument("--no-register", action="store_true", help="log the run but do not register")

    e = sub.add_parser("evaluate", help="held-out metrics, figures, docs/evaluation.md")
    e.add_argument("--dataset", required=True)
    e.add_argument("--model", required=True, help="bundle directory")
    e.add_argument("--labels", required=True)
    e.add_argument("--messages", help="messages file, for the fast-path rules (optional)")
    e.add_argument("--report", help="Markdown report path")
    e.add_argument("--json", help="results JSON (default: <model>/evaluation.json)")
    e.add_argument("--figures", help="directory for PNG figures")
    e.add_argument("--no-experiments", action="store_true", help="skip the retraining experiments")
    e.add_argument("--tracking-uri")
    e.add_argument("--no-mlflow", action="store_true")

    r = sub.add_parser("report", help="re-render the Markdown report from an evaluation JSON")
    r.add_argument("--json", required=True)
    r.add_argument("--report", required=True)

    sub.add_parser("serve", help="run the inference service (default)")
    return ap


def main(argv: list[str] | None = None) -> int:
    from dronenet_common.logs import setup_logging

    args = parser().parse_args(argv)
    cfg = MlConfig.from_env()
    setup_logging("ml")
    if args.command == "build-dataset" and args.messages and not args.labels:
        print("--labels is required with --messages", file=sys.stderr)
        return 2
    commands = {
        "build-dataset": _cmd_build_dataset,
        "train": _cmd_train,
        "evaluate": _cmd_evaluate,
        "report": _cmd_report,
        "serve": _cmd_serve,
        None: _cmd_serve,
    }
    return commands[args.command](args, cfg)


if __name__ == "__main__":
    raise SystemExit(main())
