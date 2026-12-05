"""Turn what a :class:`~e2e.phases.FullRun` recorded into one results document (JSON-ready)."""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from collections.abc import Callable
from typing import Any, TypeVar

from e2e import analysis as an
from e2e import checks
from e2e.phases import FullRun, metrics_snapshot
from e2e.runs import RunRecord

log = logging.getLogger("e2e.collect")

EXTRA_INDEX = 100_000  # probes, recovery and load runs (see FullRun._next_index)
T = TypeVar("T")
_EMPTY_AGENT: dict[str, Any] = {
    "alerts": 0,
    "investigations": 0,
    "alerts_investigated": 0,
    "duplicate_investigations": 0,
    "status": {},
    "decision": {},
    "provider": {},
    "degraded_reasons": {},
    "checker_ok": 0,
    "checker_failed": [],
    "checker_failed_n": 0,
}
_EMPTY_CONTROLS: dict[str, Any] = {
    "stream_controls": 0,
    "db_controls": 0,
    "untraced": ["(not checked)"],
    "agent_requests": 0,
    "approvals": {},
}
_EMPTY_INTEGRITY: dict[str, Any] = {
    "outages": [],
    "messages_on_stream": 0,
    "messages_stored": 0,
    "alerts_on_stream": 0,
    "alerts_missing_in_db": [],
    "alerts_missing_in_db_n": -1,
}


def _fill_labels(runs: list[RunRecord], labels: list[Any]) -> None:
    by_run: dict[str, dict[str, float]] = defaultdict(dict)
    for lab in labels:
        phase = str(getattr(lab.phase, "value", lab.phase))
        by_run[str(lab.run_id)][phase] = lab.ts
        signal = getattr(lab, "first_malicious_ts", None)
        if phase == "start" and signal is not None:
            by_run[str(lab.run_id)]["first_malicious"] = signal
    for r in runs:
        got = by_run.get(r.run_id, {})
        r.label_start, r.label_end = got.get("start"), got.get("end")
        r.label_first_malicious = got.get("first_malicious")


def _window(r: RunRecord) -> an.RunWindow | None:
    if r.label_start is None:
        return None
    return an.RunWindow(
        r.planned.index,
        r.planned.attack_type,
        r.planned.attacker_port,
        r.label_start,
        r.label_end if r.label_end is not None else r.wall_end,
        r.label_first_malicious,
    )


def _alerts(run: FullRun) -> tuple[list[an.AlertSeen], dict[str, Any]]:
    entries = run.streams.alerts()
    firsts = an.first_publications((str(e.alert.alert_id), e.published, e.alert) for e in entries)
    evidence = {m for _, a in firsts.values() for m in a.evidence_msg_ids}
    msgs = run.streams.messages(evidence)
    seen = [
        an.AlertSeen(
            alert_id=aid,
            published=pub,
            ts=a.ts,
            drone_id=a.drone_id,
            attack_type=str(getattr(a.attack_type, "value", a.attack_type)),
            model_version=a.model_version,
            evidence_ports=frozenset(msgs[m].src_port for m in a.evidence_msg_ids if m in msgs),
        )
        for aid, (pub, a) in firsts.items()
    ]
    return seen, {"firsts": firsts, "msgs": msgs, "publications": len(entries)}


def _hops(
    run: FullRun, seen: list[an.AlertSeen], ctx: dict[str, Any], attributed: set[str]
) -> dict[str, Any]:
    """Per-hop latencies for attributed alerts (CLAUDE.md "Latency budget")."""
    firsts, msgs = ctx["firsts"], ctx["msgs"]
    capture: list[float] = []
    window_to_pub: list[float] = []
    last_evidence_to_pub: list[float] = []
    to_ws: list[float] = []
    ws = run.monitor.alerts if run.monitor else {}
    for a in seen:
        if a.alert_id not in attributed:
            continue
        alert = firsts[a.alert_id][1]
        ev = [m for m in alert.evidence_msg_ids if m in msgs]
        capture += [(int(m.split("-")[0]) / 1000 - msgs[m].ts) * 1000 for m in ev]
        if a.is_rule and ev:
            last = max(msgs[m].ts for m in ev)
            last_evidence_to_pub.append((a.published - last) * 1000)
        elif not a.is_rule:
            window_to_pub.append((a.published - a.ts) * 1000)
        if a.alert_id in ws:
            to_ws.append((ws[a.alert_id] - a.published) * 1000)
    return {
        "capture_to_stream_ms": an.pcts(capture),
        "rule_last_evidence_to_alert_ms": an.pcts(last_evidence_to_pub),
        "model_window_end_to_alert_ms": an.pcts(window_to_pub),
        "alert_to_ws_ms": an.pcts(to_ws),
    }


def _legit(run: FullRun) -> dict[str, Any]:
    out: dict[str, Any] = {}
    total_sent = total_lost = 0
    for phase, st in run.legit.summary().items():
        sent, received = int(st["sent"]), int(st["received"])
        lost = sent - received
        total_sent += sent
        total_lost += lost
        out[phase] = {
            "sent": sent,
            "received": received,
            "lost": lost,
            "transit_ms": an.pcts(list(st["transit_ms"])),  # type: ignore[arg-type]
        }
    return {
        "phases": out,
        "sent": total_sent,
        "lost": total_lost,
        "schedule_restarts": len(run.legit.restarts),
    }


def _integrity(run: FullRun) -> dict[str, Any]:
    dsn = run.stack.database_dsn()
    out: list[dict[str, Any]] = []
    for entry in run.rec.resilience:
        a, b = entry["outage"]
        b += 15.0  # the recovery attack and the consumers catching up
        stream_ids = run.streams.message_ids_between(int(a * 1000), int(b * 1000))
        stored = checks.persisted(dsn, a - 5, b + 5)
        res = an.stream_integrity(stored["messages"], stream_ids)
        out.append({"service": entry["service"], **res})
    stream_alerts = {str(e.alert.alert_id) for e in run.streams.alerts()}
    stored_alerts = checks.stored_alert_ids(dsn)
    xlen = int(run.streams.client.xlen("mav:messages"))
    return {
        "outages": out,
        "messages_on_stream": xlen,
        "messages_stored": checks.message_count(dsn),
        "alerts_on_stream": len(stream_alerts),
        "alerts_missing_in_db": sorted(stream_alerts - stored_alerts)[:10],
        "alerts_missing_in_db_n": len(stream_alerts - stored_alerts),
    }


def _safe(errors: list[str], name: str, fn: Callable[[], T], default: T) -> T:
    """One failing check is reported, not allowed to lose the rest of a long run."""
    try:
        return fn()
    except Exception as exc:
        log.exception("collecting %s failed", name)
        errors.append(f"collect {name}: {type(exc).__name__}: {exc}")
        return default


def collect(run: FullRun) -> dict[str, Any]:
    t0 = time.time()
    errs = run.rec.errors
    rec = run.rec
    _fill_labels(rec.runs, run.streams.labels())
    seen, ctx = _alerts(run)
    windows = [w for r in rec.runs if (w := _window(r)) is not None]
    per_run, unattributed = an.attribute(seen, windows, run.cfg.gap_s)
    ws_first = run.monitor.alerts if run.monitor else {}
    main = [w for w in windows if w.index < EXTRA_INDEX]
    results = [an.run_result(w, per_run.get(w.index, []), ws_first) for w in main]
    by_index = {r.planned.index: r for r in rec.runs}
    extra = {
        w.index: an.run_result(w, per_run.get(w.index, []), ws_first)
        for w in windows
        if w.index >= EXTRA_INDEX
    }
    attributed = {a.alert_id for alerts in per_run.values() for a in alerts}
    for p in rec.probes:
        res = extra.get(p["probe"]["planned"]["index"])
        p["alerts_during_probe"] = len(res.alert_ids) if res else None
    for entry in rec.resilience:
        res = extra.get(entry["recovery_run"]["planned"]["index"])
        entry["recovery"] = res.__dict__ if res else None
    if rec.load:
        res = extra.get(rec.load["run"]["planned"]["index"])
        rec.load["detection"] = res.__dict__ if res else None
    dsn = run.stack.database_dsn()
    legit_s = sum(p["end"] - p["start"] for p in rec.phases if p["name"] != "settle")
    sensor = metrics_snapshot(run.stack.sensor_metrics_url)
    ml = metrics_snapshot(run.stack.ml_metrics_url)
    out: dict[str, Any] = {
        "detection": an.summarize(results),
        "runs": [
            {
                **r.__dict__,
                "scenario_id": by_index[r.index].planned.scenario_id,
                "param_set": by_index[r.index].planned.param_set,
                "error": by_index[r.index].error,
            }
            for r in results
        ],
        "runs_without_label": [r.planned.scenario_id for r in rec.runs if r.label_start is None],
        "false_alarms_normal": an.false_alarms_per_hour(seen, rec.normal_spans),
        "unattributed_alerts": {
            "n": len(unattributed),
            "per_hour_of_traffic": len(unattributed) / (legit_s / 3600) if legit_s else None,
            "examples": [
                {"alert_id": a.alert_id, "attack_type": a.attack_type, "model": a.model_version}
                for a in unattributed[:10]
            ],
        },
        "alert_publications": ctx["publications"],
        "alerts": len(seen),
        "hops": _hops(run, seen, ctx, attributed),
        "legit": _legit(run),
        "approvals": rec.approvals,
        "probes": rec.probes,
        "resilience": rec.resilience,
        "load": rec.load,
        "agent": _safe(errs, "agent", lambda: checks.agent_runs(dsn), _EMPTY_AGENT),
        "controls": _safe(
            errs,
            "controls",
            lambda: checks.control_trace(
                dsn, [str(c.control_id) for _, c in run.streams.controls()]
            ),
            _EMPTY_CONTROLS,
        ),
        "integrity": _safe(errs, "integrity", lambda: _integrity(run), _EMPTY_INTEGRITY),
        "sensor_metrics": {k: v for k, v in sensor.items() if k.startswith("sensor_")},
        "ml_metrics": {
            k: v
            for k, v in ml.items()
            if k.startswith(("ml_window_inference_ms", "ml_windows", "ml_alerts", "ml_model_info"))
        },
        "phases": rec.phases,
        "errors": rec.errors,
        "ws_monitor": {
            "frames": run.monitor.frames if run.monitor else 0,
            "reconnects": run.monitor.reconnects if run.monitor else 0,
            "dropped": run.monitor.dropped if run.monitor else 0,
        },
    }
    log.info("collected results in %.1f s", time.time() - t0)
    return out
