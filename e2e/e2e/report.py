"""Results -> ``e2e/results/<run_id>.json``, a section in ``docs/evaluation.md``, figures.

The section sits between ``BEGIN`` and ``END`` markers, which the ML report generator keeps when it
rewrites the rest of the file (``ml.report.preserve_blocks``). Every verdict compares a measured
number with the target in ``docs/requirements.md``; nothing is marked as met without a number.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

BEGIN = "<!-- e2e:begin -->"
END = "<!-- e2e:end -->"

# Light-surface tokens (the reports are rendered on GitHub's light theme).
INK = "#191919"
INK_2 = "#666666"
SERIES = "#257de0"
GRID = "#e6e6e6"

TARGET_P95_MS = 500.0
TARGET_P99_MS = 1000.0
TARGET_FAST_P95_MS = 200.0
TARGET_FA_PER_H = 1.0
TARGET_BLOCK_S = 1.0
TARGET_WS_P95_DEV_MS = 20.0


def _ms(v: float | None) -> str:
    return "—" if v is None else f"{v:,.0f} ms" if v >= 10 else f"{v:.1f} ms"


def _s(v: float | None, nd: int) -> str:
    return "—" if v is None else f"{v:.{nd}f} s"


def _yes_or(problems: list[str]) -> str:
    return "yes" if not problems else "no — " + ", ".join(problems)


def _slow_drops(load: dict[str, Any]) -> str:
    if "server_dropped" in load:
        return f"server dropped {int(load['server_dropped']):,} messages for the slow client"
    return "slow client's drop count not observable (its frames queue up; see Load)"


def _pct(v: float | None) -> str:
    return "—" if v is None else f"{v * 100:.0f} %"


def _ok(cond: bool | None) -> str:
    return "n/a" if cond is None else ("met" if cond else "**not met**")


def _le(v: float | None, limit: float) -> bool | None:
    return None if v is None else v <= limit


def verdicts(res: dict[str, Any]) -> list[tuple[str, str, str, bool | None]]:
    """(id, target, measured, met) for the summary table."""
    det = res["detection"]
    per_type = det["per_type"]
    worst_p95 = max((t["first_correct_ms"]["p95"] or 0.0 for t in per_type.values()), default=None)
    worst_p99 = max((t["first_correct_ms"]["p99"] or 0.0 for t in per_type.values()), default=None)
    signal = [t.get("first_correct_signal_ms") or {} for t in per_type.values()]
    sig_p95 = max((s.get("p95") or 0.0 for s in signal), default=None) if signal else None
    sig_p99 = max((s.get("p99") or 0.0 for s in signal), default=None) if signal else None
    if not any(s.get("p95") is not None for s in signal):  # a run recorded before ADR-0017
        sig_p95 = sig_p99 = None
    any_p95 = det["overall"]["first_any_ms"]["p95"]
    undetected = sum(t["runs"] - t["detected"] for t in per_type.values())
    fa = res["false_alarms_normal"]
    ctl = res["controls"]
    agent = res["agent"]
    legit = res["legit"]
    probes = res["probes"]
    applied = [a["applied_s"] for a in res["approvals"] if a.get("applied_s") is not None]
    leaked = sum(p["attacker_frames_delivered"] for p in probes)
    integ = res["integrity"]
    lost_msgs = sum(o["missing"] for o in integ["outages"])
    dup_msgs = sum(o["duplicates"] for o in integ["outages"])
    load = res.get("load") or {}
    fast = [c for c in load.get("clients", [])]
    ws_p95 = max((c["interval_ms"]["p95"] or 0.0 for c in fast), default=None)
    fast_dropped = sum(c["dropped_total"] for c in fast)
    repro = res.get("repro") or {}
    rows: list[tuple[str, str, str, bool | None]] = [
        (
            "NFR-1 / M-5",
            "per type: p95 < 500 ms, p99 < 1 s (label start → correct-type alert)",
            f"worst type p95 {_ms(worst_p95)}, p99 {_ms(worst_p99)}",
            (
                None
                if worst_p95 is None
                else worst_p95 < TARGET_P95_MS and (worst_p99 or 0) < TARGET_P99_MS
            ),
        ),
        (
            "NFR-1 / M-5 (from signal)",
            "the same, from the first malicious frame (`first_malicious_ts`, ADR-0017)",
            f"worst type p95 {_ms(sig_p95)}, p99 {_ms(sig_p99)}",
            (
                None
                if sig_p95 is None
                else sig_p95 < TARGET_P95_MS and (sig_p99 or 0) < TARGET_P99_MS
            ),
        ),
        (
            "M-5 fast path",
            "first alert of any type p95 < 200 ms",
            _ms(any_p95),
            None if any_p95 is None else any_p95 < TARGET_FAST_P95_MS,
        ),
        (
            "Detection",
            "every attack run raises an alert of its own type",
            f"{det['overall']['detected']}/{det['overall']['runs']} runs ({undetected} missed)",
            undetected == 0,
        ),
        (
            "M-4",
            "≤ 1 alert per hour of normal flight",
            f"{fa['alerts']} alerts in {fa['normal_s'] / 60:.1f} min",
            None if fa["per_hour"] is None else fa["per_hour"] <= TARGET_FA_PER_H,
        ),
        (
            "M-7",
            "approval → block applied < 1 s",
            f"max {max(applied):.2f} s over {len(applied)} blocks" if applied else "no block",
            None if not applied else max(applied) < TARGET_BLOCK_S,
        ),
        (
            "M-7 enforcement",
            "a blocked attacker's frames are dropped",
            f"{leaked} of {sum(p['sent'] for p in probes)} probe frames delivered",
            None if not probes else leaked == 0,
        ),
        (
            "M-8",
            "0 legitimate GCS/drone packets lost",
            f"{legit['lost']} of {legit['sent']:,} lost",
            legit["lost"] == 0,
        ),
        (
            "M-12",
            "0 controls without an approved, audited approval",
            f"{len(ctl['untraced'])} of {ctl['stream_controls']} untraced",
            len(ctl["untraced"]) == 0,
        ),
        (
            "M-10 / FR-35",
            "every agent report passes the citation and number checker",
            f"{agent['checker_ok']}/{agent['investigations']} passed",
            agent["checker_failed_n"] == 0 and agent["investigations"] > 0,
        ),
        (
            "NFR-10",
            "restarting any service loses no message or alert; no duplicates",
            f"{lost_msgs} messages missing, {dup_msgs} duplicated, "
            f"{integ['alerts_missing_in_db_n']} alerts missing, "
            f"{agent['duplicate_investigations']} duplicate investigations",
            lost_msgs == 0
            and dup_msgs == 0
            and integ["alerts_missing_in_db_n"] == 0
            and agent["duplicate_investigations"] == 0,
        ),
        (
            "NFR-7",
            "batches every 100 ms (p95 within ±20 ms); a slow client does not slow others",
            (
                "—"
                if ws_p95 is None
                else f"fast clients' interval p95 {_ms(ws_p95)}, {fast_dropped} messages dropped "
                f"for them; {_slow_drops(load)}"
            ),
            (
                None
                if ws_p95 is None
                else abs(ws_p95 - 100) <= TARGET_WS_P95_DEV_MS and fast_dropped == 0
            ),
        ),
        (
            "M-16 / NFR-32",
            "same dataset hash; macro-F1 within ±0.01",
            (
                "skipped"
                if not repro or repro.get("skipped")
                else (
                    (
                        f"hash {'same' if repro.get('same_dataset_hash') else 'different'}, "
                        f"Δ macro-F1 "
                        + ", ".join(f"{k} {v:+.4f}" for k, v in repro.get("delta", {}).items())
                    )
                    if "delta" in repro
                    else f"pipeline failed (exit {repro.get('exit_code')})"
                )
            ),
            None if not repro or repro.get("skipped") else bool(repro.get("passed")),
        ),
    ]
    return rows


def render(res: dict[str, Any], figure: Path | None, report: Path) -> str:
    meta = res["meta"]
    lines: list[str] = [BEGIN, "", "## End-to-end run (Phase 7)", ""]
    a = lines.append
    a(
        "_Generated by `make e2e"
        + ("-quick" if meta["quick"] else "")
        + "` (`e2e/`, ADR-0010). Do not edit by hand: the next run replaces this section._"
    )
    a("")
    a("| | |")
    a("|---|---|")
    a(f"| Run ID | `{meta['run_id']}` |")
    a(f"| Commit | `{meta['commit']}` |")
    a(f"| Date (UTC) | {meta['started_utc']} |")
    a(f"| Mode | {'quick' if meta['quick'] else 'full'} ({meta['target']} stack) |")
    a(f"| Duration | {meta['duration_s'] / 60:.1f} min |")
    a(f"| Model | `{meta.get('model_version', '?')}` |")
    analyst = (
        "offline reference analyst, ADR-0010"
        if meta["llm_provider"] == "reference"
        else "live LLM sample"
    )
    a(f"| Analyst | `{meta['llm_provider']}` provider ({analyst}) |")
    a(
        f"| Traffic | {meta['drones']} drones + GCS, {meta['runs_per_type']} runs per attack type, "
        f"{meta['normal_min']:g} min normal flight |"
    )
    a(f"| Results | `{meta['results_file']}` |")
    a("")
    a("### Targets")
    a("")
    a("| ID | Target | Measured | Verdict |")
    a("|---|---|---|---|")
    for rid, target, measured, met in verdicts(res):
        a(f"| {rid} | {target} | {measured} | {_ok(met)} |")
    a("")
    _detection_table(res, a)
    if figure is not None:
        rel = Path(_relpath(figure, report.parent))
        a(f"![Detection latency per attack run]({rel.as_posix()})")
        a("")
    _hops(res, a)
    _blocks(res, a)
    _resilience(res, a)
    _load(res, a)
    _agent(res, a)
    _caveats(res, a)
    lines.append(END)
    return "\n".join(lines) + "\n"


def _relpath(path: Path, start: Path) -> str:
    import os

    return os.path.relpath(path, start)


def _signal_p95(s: dict[str, Any]) -> str:
    """p95 from the first malicious frame; '—' for a run recorded before ADR-0017."""
    return _ms((s.get("first_correct_signal_ms") or {}).get("p95"))


def _detection_table(res: dict[str, Any], a: Any) -> None:
    a("### Detection per attack type")
    a("")
    a(
        "Latency is wall-clock time from the label `start` (written just before the first attack "
        "packet) to the alert entry on `mav:alerts`; *WS* is its arrival at a WebSocket client. "
        "*From signal* measures the same alert from the label's `first_malicious_ts` (ADR-0017): "
        "the first frame that carries the attack's signal, which differs from the start only for "
        "replay (its first repeated frame). "
        "*Any* counts the first alert of any type from the attacker's endpoint; *ML* counts "
        "model alerts (XGBoost / Isolation Forest) only, not the fast-path rules."
    )
    a("")
    a(
        "| Attack type | Runs | Correct type | Any alert | Correct p50 | Correct p95 | "
        "Correct p99 | From signal p95 | Any p95 | ML alert | ML p95 | WS p95 |"
    )
    a("|---|---|---|---|---|---|---|---|---|---|---|---|")
    det = res["detection"]
    for t, s in sorted(det["per_type"].items()):
        a(
            f"| {t} | {s['runs']} | {_pct(s['detection_rate'])} | {_pct(s['any_alert_rate'])} | "
            f"{_ms(s['first_correct_ms']['p50'])} | {_ms(s['first_correct_ms']['p95'])} | "
            f"{_ms(s['first_correct_ms']['p99'])} | {_signal_p95(s)} | "
            f"{_ms(s['first_any_ms']['p95'])} | "
            f"{_pct(s['ml_detection_rate'])} | {_ms(s['first_ml_ms']['p95'])} | "
            f"{_ms(s['ws_ms']['p95'])} |"
        )
    o = det["overall"]
    a(
        f"| **all** | {o['runs']} | {_pct(o['detection_rate'])} | {_pct(o['any_alert_rate'])} | "
        f"{_ms(o['first_correct_ms']['p50'])} | {_ms(o['first_correct_ms']['p95'])} | "
        f"{_ms(o['first_correct_ms']['p99'])} | {_signal_p95(o)} | "
        f"{_ms(o['first_any_ms']['p95'])} | "
        f"{_pct(o['ml_detection_rate'])} | {_ms(o['first_ml_ms']['p95'])} | "
        f"{_ms(o['ws_ms']['p95'])} |"
    )
    a("")
    wrong = {t: s["wrong_first_type"] for t, s in det["per_type"].items() if s["wrong_first_type"]}
    if wrong:
        a(
            "First alert of another type (the fast-path rule's first guess, refined later): "
            + "; ".join(f"`{t}` → {', '.join(f'`{w}`' for w in ws)}" for t, ws in wrong.items())
            + "."
        )
        a("")
    if "replay" in det["per_type"]:
        a(
            "The replay scenario (`attacks.generators._replay`) first sends 5 or 8 fresh frames "
            "and "
            "only then repeats them, so the first repeated frame comes 0.5 s (parameter set 0) or "
            "0.8 s (set 2) after the label start; set 1 replays 10 times faster. Its correct-type "
            "latency from the start includes that capture phase; *From signal* starts at the "
            "first repeated frame. The fresh frames are alerted at once as other types (*Any* "
            "column)."
        )
        a("")
    fa, un = res["false_alarms_normal"], res["unattributed_alerts"]
    a(
        f"False alarms: {fa['alerts']} alerts during {fa['normal_s'] / 60:.1f} min of normal flight"
        + (f" ({fa['per_hour']:.1f} per hour)" if fa["per_hour"] is not None else "")
        + f"; {un['n']} alerts over the whole run whose evidence matched no attacker."
    )
    a("")


def _hops(res: dict[str, Any], a: Any) -> None:
    h = res["hops"]
    a("### Latency per hop")
    a("")
    a("| Hop | Budget | p50 | p95 | p99 | n |")
    a("|---|---|---|---|---|---|")
    rows = [
        (
            "Capture → `mav:messages` (decode + publish; entry IDs have 1 ms resolution)",
            "≤ 20 ms",
            h["capture_to_stream_ms"],
        ),
        ("Last rule evidence → rule alert", "—", h["rule_last_evidence_to_alert_ms"]),
        (
            "Window end → model alert (inference + publish)",
            "≤ 30 ms + wait for next hop",
            h["model_window_end_to_alert_ms"],
        ),
        (
            "Alert → WebSocket client (backend fan-out)",
            "≤ 50 ms + 100 ms batch",
            h["alert_to_ws_ms"],
        ),
    ]
    for name, budget, p in rows:
        a(f"| {name} | {budget} | {_ms(p['p50'])} | {_ms(p['p95'])} | {_ms(p['p99'])} | {p['n']} |")
    legit = res["legit"]["phases"]
    transit = [v["transit_ms"] for k, v in legit.items() if k in ("normal", "gap")]
    if transit:
        t = transit[0]
        a(
            f"| Proxy transit of legitimate frames (normal flight) | < 5 ms | {_ms(t['p50'])} | "
            f"{_ms(t['p95'])} | {_ms(t['p99'])} | {t['n']} |"
        )
    ml = res.get("ml_metrics", {})
    q = {k.split('quantile="')[1].rstrip('"}'): v for k, v in ml.items() if "inference_ms{" in k}
    if q:
        a(
            f"| ML window inference (service counter) | ≤ 30 ms | {_ms(q.get('0.5'))} | "
            f"{_ms(q.get('0.95'))} | {_ms(q.get('0.99'))} | — |"
        )
    a("")


def _blocks(res: dict[str, Any], a: Any) -> None:
    a("### Human-approved blocks")
    a("")
    a(
        "After the first detected run of each type, the admin approved the agent's block request, "
        "then the harness re-sent the same attack from the same endpoint for 2 s (the probe)."
    )
    a("")
    a(
        "| Attack type | Agent request | Target = attacker | Block applied | Probe frames "
        "| Dropped | Delivered |"
    )
    a("|---|---|---|---|---|---|---|")
    probes = {p["attack_type"]: p for p in res["probes"]}
    for ap in res["approvals"]:
        p = probes.get(ap["attack_type"]) if ap["outcome"] == "approved" else None
        a(
            f"| {ap['attack_type']} | {ap['outcome']} | "
            f"{'yes' if ap.get('target_is_attacker') else ('—' if p is None else 'no')} | "
            f"{_s(ap.get('applied_s'), 2)} | "
            f"{'—' if p is None else p['sent']} | {'—' if p is None else int(p['blocked'])} | "
            f"{'—' if p is None else p['attacker_frames_delivered']} |"
        )
    missing = sorted(
        set(res["meta"]["attack_types"]) - {ap["attack_type"] for ap in res["approvals"]}
    )
    for t in missing:
        a(f"| {t} | not reached | — | — | — | — | — |")
    ctl = res["controls"]
    a("")
    a(
        f"`mav:control` entries: {ctl['stream_controls']}; every one traced to an approved, "
        f"audited approval: {_yes_or(ctl['untraced'])}. "
        f"Approvals by status: "
        + ", ".join(f"{k} {v}" for k, v in sorted(ctl["approvals"].items()))
        + "."
    )
    a("")


def _resilience(res: dict[str, Any], a: Any) -> None:
    a("### Resilience (service restarts under traffic)")
    a("")
    a(
        "| Service | Down | Restart | Messages on stream | Stored | Missing | Duplicated "
        "| Not published (fail-open) | Detected after restart |"
    )
    a("|---|---|---|---|---|---|---|---|---|")
    integ = {o["service"]: o for o in res["integrity"]["outages"]}
    for r in res["resilience"]:
        o = integ.get(r["service"], {})
        rec = r.get("recovery") or {}
        down = r["outage"][1] - r["outage"][0]
        a(
            f"| {r['service']} | {down:.1f} s | "
            f"{_s(r.get('restart_s'), 1)} | "
            f"{o.get('stream', '—')} | {o.get('db', '—')} | {o.get('missing', '—')} | "
            f"{o.get('duplicates', '—')} | {int(r.get('sensor_publish_dropped', 0))} | "
            f"{'yes' if rec.get('detected_correct') else 'no'}"
            + (f" ({_ms(rec.get('first_correct_ms'))})" if rec.get("first_correct_ms") else "")
            + " |"
        )
    i = res["integrity"]
    a("")
    a(
        f"Whole run: {i['messages_on_stream']:,} messages on `mav:messages`, "
        f"{i['messages_stored']:,} stored; {i['alerts_on_stream']} alerts on `mav:alerts`, "
        f"{i['alerts_missing_in_db_n']} missing in the database. While Redis is down the proxy "
        "keeps forwarding and does not publish (NFR-9); those frames are counted as *not "
        "published*, not as lost."
    )
    a("")


def _load(res: dict[str, Any], a: Any) -> None:
    load = res.get("load") or {}
    if not load:
        return
    a("### Load")
    a("")
    legit = res["legit"]["phases"].get("load", {})
    t = legit.get("transit_ms", {})
    a(
        f"A flood of {load['flood_packets']:,} frames at {load['flood_rate_hz']:,.0f} frames/s "
        f"(target {load['rate_hz_target']:,.0f}) for {load['end'] - load['start']:.0f} s, on top "
        f"of normal flight, with {len(load['clients']) + 1} WebSocket clients (one slow). "
        f"Sensor: {int(load['sensor_forwarded']):,} forwarded, {int(load['sensor_published']):,} "
        f"published, {int(load['sensor_publish_dropped'])} not published. Legitimate frames "
        f"during the flood: {legit.get('lost', '—')} lost, transit p50 {_ms(t.get('p50'))}, "
        f"p95 {_ms(t.get('p95'))}, p99 {_ms(t.get('p99'))}."
    )
    a("")
    a(
        "| Client | Frames | Interval p50 | Interval p95 | Within 100 ± 20 ms | Messages received "
        "| Drops reported to it |"
    )
    a("|---|---|---|---|---|---|---|")
    for c in [*load["clients"], load["slow_client"]]:
        a(
            f"| {c['name']}{' (slow)' if c['slow'] else ''} | {c['frames']} | "
            f"{_ms(c['interval_ms']['p50'])} | {_ms(c['interval_ms']['p95'])} | "
            f"{_pct(c['within_20ms_share'])} | {int(c['messages_total']):,} | "
            f"{int(c['dropped_total']):,} |"
        )
    a("")
    slow = load["slow_client"]
    a(
        f"The slow client reads about 20 KB/s through a 4 KB socket buffer. It received "
        f"{slow['frames']} frames during the flood: frames queued before and during it, which is "
        "why it shows long intervals. The server drops its messages while its previous frame is "
        "still being sent and reports the count in its *next* frame, which it had not read yet "
        "when the phase ended. "
        + (
            f"The backend's own counter shows {int(load['server_dropped']):,} messages dropped "
            f"and {int(load['server_disconnects'])} clients closed during the flood."
            if "server_dropped" in load
            else "This run did not read the backend's drop counter (added after it); the Phase 4 "
            "load test (`backend/tests/load/test_ws_load.py`) checks that drops are reported."
        )
    )
    a("")


def _agent(res: dict[str, Any], a: Any) -> None:
    g = res["agent"]
    a("### Agent investigations")
    a("")
    a(
        f"{g['investigations']} investigations for {g['alerts']} stored alerts "
        f"({g['alerts_investigated']} alerts investigated). Status: "
        + ", ".join(f"{k} {v}" for k, v in sorted(g["status"].items()))
        + ". Decisions: "
        + ", ".join(f"{k} {v}" for k, v in sorted(g["decision"].items()))
        + ". Provider: "
        + ", ".join(f"`{k}` {v}" for k, v in sorted(g["provider"].items()))
        + f". Checker: {g['checker_ok']} passed, {g['checker_failed_n']} failed."
    )
    a("")
    evals = agent_eval_summaries()
    if evals:
        a(
            "Agent eval set (`backend/agent/evals`, M-9; committed reports in `docs/evals/`): "
            + "; ".join(
                f"{mode} — {s['cases']} cases, "
                f"decision accuracy {s['decision_accuracy'] * 100:.0f} %, "
                f"checker pass rate {s['checker_pass_rate'] * 100:.0f} %, "
                f"{s['false_blocks']} false blocks"
                for mode, s in evals.items()
            )
            + ". The live-LLM score (M-9) needs an API key and is run separately."
        )
        a("")


def agent_eval_summaries(root: Path | None = None) -> dict[str, dict[str, Any]]:
    """The committed agent eval summaries (``docs/evals/agent-eval-<mode>.json``)."""
    base = (root or Path(__file__).resolve().parents[2]) / "docs" / "evals"
    out: dict[str, dict[str, Any]] = {}
    for mode in ("reference", "no-llm", "live"):
        f = base / f"agent-eval-{mode}.json"
        if f.exists():
            try:
                out[mode] = json.loads(f.read_text(encoding="utf-8"))["summary"]
            except (ValueError, KeyError):
                continue
    return out


def _caveats(res: dict[str, Any], a: Any) -> None:
    a("### Caveats")
    a("")
    meta = res["meta"]
    items = [
        "Traffic is the synthetic normal-flight generator and the Phase 3b attack simulator, "
        "played on the real ports. PX4 SITL was not running"
        + (" (cloud container, no Docker)." if meta["target"] == "local" else "."),
        (
            "The analyst is the offline reference provider, so these numbers say nothing about a "
            "live LLM's report quality (M-11 is scored separately)."
            if meta["llm_provider"] == "reference"
            else "The analyst is a live LLM: a small sample (one run per attack type)."
        ),
        "Every service runs on one host, so hop latencies share one clock and one CPU.",
    ]
    if meta["quick"]:
        items.append("Quick mode: few runs per type, so p95/p99 rest on very few samples.")
    for e in res.get("errors", []):
        items.append(f"Error during the run: {e}")
    for it in items:
        a(f"- {it}")
    a("")


def write_section(report: Path, section: str) -> None:
    """Replace the marked section in ``report`` (or append it)."""
    text = report.read_text(encoding="utf-8") if report.exists() else ""
    if BEGIN in text and END in text:
        head, rest = text.split(BEGIN, 1)
        _, tail = rest.split(END, 1)
        new = head + section.rstrip("\n") + tail
    else:
        new = text.rstrip("\n") + "\n\n" + section
    report.write_text(new, encoding="utf-8")


def latency_figure(runs: Sequence[dict[str, Any]], path: Path) -> Path | None:
    """One row per attack type: every run's latency to a correct-type alert, p95 tick, target."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    by_type: dict[str, list[float]] = {}
    totals: dict[str, int] = {}
    for r in runs:
        totals[r["attack_type"]] = totals.get(r["attack_type"], 0) + 1
        if r.get("first_correct_ms") is not None:
            by_type.setdefault(r["attack_type"], []).append(max(r["first_correct_ms"], 0.5))
    if not by_type:
        return None
    types = sorted(by_type)
    fig, ax = plt.subplots(figsize=(8, 0.45 * len(types) + 1.4), dpi=150)
    fig.patch.set_facecolor("white")
    from e2e.analysis import percentile

    for i, t in enumerate(types):
        xs = by_type[t]
        jitter = [i + ((k % 5) - 2) * 0.06 for k in range(len(xs))]
        ax.scatter(xs, jitter, s=22, color=SERIES, alpha=0.75, linewidths=0, zorder=3)
        p95 = percentile(xs, 95)
        if p95 is not None:
            ax.plot([p95, p95], [i - 0.3, i + 0.3], color=INK, linewidth=2, zorder=4)
    ax.axvline(TARGET_P95_MS, color=INK_2, linestyle=(0, (4, 3)), linewidth=1, zorder=2)
    ax.text(
        TARGET_P95_MS * 1.04,
        len(types) - 0.45,
        "p95 target 500 ms",
        color=INK_2,
        fontsize=8,
        va="center",
    )
    ax.set_xscale("log")
    ax.set_xlim(0.4, max(2000.0, max(max(v) for v in by_type.values()) * 1.5))
    labels = [f"{t}  ({len(by_type[t])}/{totals[t]})" for t in types]
    ax.set_yticks(range(len(types)), labels, fontsize=9, color=INK)
    ax.set_ylim(-0.6, len(types) - 0.2)
    ax.invert_yaxis()
    ax.set_xlabel("label start → first correct-type alert (ms, log scale)", fontsize=9, color=INK_2)
    ax.set_title(
        "Detection latency per attack run (dots) and p95 (bar); (detected/runs)",
        fontsize=10,
        color=INK,
        loc="left",
    )
    ax.grid(axis="x", color=GRID, linewidth=0.8, zorder=0)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(axis="x", colors=INK_2, labelsize=8)
    ax.tick_params(axis="y", length=0)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, facecolor="white")
    plt.close(fig)
    return path


def write_results(res: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(res, indent=1, default=str) + "\n", encoding="utf-8")
