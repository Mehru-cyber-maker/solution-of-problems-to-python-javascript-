"""Inference time per window (NFR-4: p95 < 30 ms) under the design load.

Design load (requirements §7): 3 drones x 250 msg/s. The synthetic recording's links carry about
30-40 msg/s, so each drone's link is replayed with ``LOAD_FACTOR`` time-compressed copies of its own
traffic interleaved (same message mix, ~250 msg/s per link) - windows then hold ~250 messages,
which is what feature extraction, scoring and SHAP must handle. Measured per hop: feature
extraction for every drone + one batched model call + SHAP for alerting windows + de-duplication,
divided by the number of windows; plus the fast-path rule cost per message.

Model: ``models/current`` (the full-data bundle, ``make -C ml train``) if present, else a bundle
trained on the mini fixture. Run: make -C ml bench  (writes ml/bench_results/inference_latency.json)
"""

from __future__ import annotations

import dataclasses
import json
import os
import platform
import time
from pathlib import Path

import numpy as np
import pytest
from tests.conftest import MINI, MINI_CFG

from ml.bundle import ModelBundle
from ml.engine import InferenceEngine
from ml.io import Msg, iter_jsonl, sort_messages

pytestmark = pytest.mark.bench

ROOT = Path(__file__).resolve().parents[3]
RESULTS = Path(__file__).resolve().parents[2] / "bench_results"
OUT = RESULTS / "inference_latency.json"
SECONDS = float(os.environ.get("BENCH_SECONDS", "120"))
LOAD_FACTOR = 7  # ~35 msg/s per link x 7 ~= 250 msg/s


def _head(path: Path, seconds: float) -> list[Msg]:
    """The first ``seconds`` of a recording (the file is written in time order)."""
    out: list[Msg] = []
    for row in iter_jsonl(path):
        m = Msg.from_entry(str(row["id"]), row["msg"])
        if out and m.ts > out[0].ts + seconds:
            break
        out.append(m)
    return sort_messages(out)


def _load(mini_bundle: ModelBundle) -> tuple[ModelBundle, list[Msg], str]:
    full = ROOT / "models" / "current"
    data = ROOT / "data" / "synth" / "messages.jsonl.gz"
    if (full / "metadata.json").exists() and data.exists():
        return (
            ModelBundle.load(full),
            _head(data, SECONDS + 1),
            "models/current + data/synth",
        )
    return mini_bundle, _head(MINI / "messages.jsonl.gz", SECONDS + 1), "mini fixture"


def _amplify(msgs: list[Msg], seconds: float, factor: int) -> list[Msg]:
    """``seconds`` of traffic, each message duplicated ``factor`` times, spread over 1/factor s."""
    t0 = msgs[0].ts
    part = [m for m in msgs if m.ts < t0 + seconds]
    out = []
    for m in part:
        for k in range(factor):
            dup = dataclasses.replace(
                m,
                ts=m.ts + k * 0.004,
                seq=(m.seq + k) % 256,
                stream_id=f"{m.stream_id}{k}",
                raw_hex=None if k else m.raw_hex,
            )
            out.append(dup)
    out.sort(key=lambda m: m.ts)
    return out


def test_inference_latency_per_window(mini_bundle: ModelBundle) -> None:
    cfg = dataclasses.replace(MINI_CFG, drones=3)
    bundle, msgs, source = _load(mini_bundle)
    stream = _amplify(msgs, SECONDS, LOAD_FACTOR)
    eng = InferenceEngine(bundle, cfg)
    per_msg: list[float] = []
    for m in stream:
        t = time.perf_counter()
        eng.process(m)
        per_msg.append((time.perf_counter() - t) * 1000)
    win = np.array(eng.window_latency_ms)
    msg_ms = np.array(per_msg)
    windows = eng.stats["windows_scored"]
    res = {
        "source": source,
        "model_version": bundle.model_version,
        "messages": len(stream),
        "msg_per_s_per_link": round(len(stream) / SECONDS / cfg.drones, 1),
        "windows_scored": windows,
        "alerting_windows": eng.stats["window_alerts_xgb"] + eng.stats["window_alerts_iforest"],
        "per_window_ms": {
            q: round(float(np.percentile(win, p)), 3)
            for q, p in (("p50", 50), ("p95", 95), ("p99", 99), ("max", 100))
        },
        "per_message_ms": {
            q: round(float(np.percentile(msg_ms, p)), 4)
            for q, p in (("p50", 50), ("p95", 95), ("p99", 99))
        },
        "target": "NFR-4: per-window p95 < 30 ms",
        "machine": {
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
            "platform": platform.platform(terse=True),
        },
    }
    RESULTS.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(res, indent=2))
    assert res["per_window_ms"]["p95"] < 30.0
