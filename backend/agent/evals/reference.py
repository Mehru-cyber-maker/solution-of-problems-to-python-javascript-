"""A rule-based reference analyst: a deterministic stand-in for the LLM in the offline eval.

It reads only what the model would be shown (the ``<untrusted_data>`` blocks of the request) and
answers in the analysis JSON format, citing like a careful analyst. Its rules, applied to the
alert's evidence packets from senders that are not configured drone/GCS endpoints:

- the sender writes (commands, mode changes, parameter or mission writes) -> ``block_sender``;
- the sender uses a sys_id that a configured endpoint uses (impersonation) -> ``block_sender``;
- the sender is a *sustained* flooder in the traffic statistics (``flood_s`` reaches
  ``flood_sustained_s``, ADR-0016) -> ``block_sender``; a short burst alone is not enough;
- otherwise (read-only, low rate, its own sys_id) -> ``monitor``;
- no outside sender in the evidence -> ``dismiss``.

It measures the pipeline around the model (tools, ledger, checker, guardrails, report), not a
language model's judgement; the live mode (``run_evals --live``) measures that. It is also the
"simple rule-based baseline" CLAUDE.md asks to report next to the model.
"""

from __future__ import annotations

import json
import re
from typing import Any

from agent.llm.base import LlmRequest, LlmResponse, Usage, UserTurn
from agent.llm.scripted import json_reply, reply

BLOCK_RE = re.compile(
    r'<untrusted_data ref="([^"]+)" source="([a-z_]+)">\n(.*?)\n</untrusted_data>', re.S
)
WRITE_TYPES = frozenset(
    {
        "COMMAND_LONG",
        "COMMAND_INT",
        "SET_MODE",
        "PARAM_SET",
        "MISSION_COUNT",
        "MISSION_ITEM",
        "MISSION_ITEM_INT",
        "MISSION_CLEAR_ALL",
        "MISSION_WRITE_PARTIAL_LIST",
        "MISSION_SET_CURRENT",
        "SET_POSITION_TARGET_LOCAL_NED",
        "SET_POSITION_TARGET_GLOBAL_INT",
    }
)


def blocks(req: LlmRequest) -> dict[str, tuple[str, dict[str, Any]]]:
    """ref -> (tool, {"args", "result"}) for every evidence block in the request."""
    out: dict[str, tuple[str, dict[str, Any]]] = {}
    for turn in req.turns:
        if isinstance(turn, UserTurn):
            for ref, tool, body in BLOCK_RE.findall(turn.text):
                out[ref] = (tool, json.loads(body))
    return out


def _endpoint(m: dict[str, Any]) -> tuple[str, int]:
    return (str(m["src_ip"]), int(m["src_port"]))


def analyse(req: LlmRequest) -> dict[str, Any]:
    ev = blocks(req)
    alert = ev["alert"][1]["result"]
    evidence_ref, packets = None, []
    stats_ref, stats = None, None
    for ref, (tool, body) in ev.items():
        if tool == "get_recent_packets" and "msg_ids" in body["args"] and evidence_ref is None:
            evidence_ref, packets = ref, body["result"].get("messages", [])
        if tool == "get_traffic_stats" and stats_ref is None and "error" not in body["result"]:
            stats_ref, stats = ref, body["result"]
    known = {(e["src_ip"], e["src_port"]) for e in (stats or {}).get("endpoints", []) if e["known"]}
    known_sys = {s for e in (stats or {}).get("endpoints", []) if e["known"] for s in e["sys_ids"]}
    endpoints = (stats or {}).get("endpoints", [])
    flood_rows = {(e["src_ip"], e["src_port"]): e for e in endpoints if not e["known"]}
    sustained_s = int((stats or {}).get("flood_sustained_s", 3))
    findings: list[dict[str, Any]] = [
        {
            "claim": (
                f"The deployed model flagged {alert['attack_type']} on drone {alert['drone_id']} "
                f"with score {alert['score']}."
            ),
            "citations": ["alert"],
        }
    ]
    outside: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for p in packets:
        m = p["msg"]
        if _endpoint(m) not in known:
            outside.setdefault(_endpoint(m), []).append(p)
    blocking: list[str] = []
    for (ip, port), ps in outside.items():
        first = ps[0]
        m = first["msg"]
        cites = [f"msg:{first['id']}"] + ([stats_ref] if stats_ref else [])
        types = sorted({str(p["msg"]["msg_type"]) for p in ps})
        findings.append(
            {
                "claim": (
                    f"Sender {ip}:{port} (sys_id {m['sys_id']}) is not a configured drone or GCS "
                    f"endpoint; its evidence packets are {', '.join(types)}."
                ),
                "citations": cites,
            }
        )
        reasons = []
        writes = [p for p in ps if p["msg"]["msg_type"] in WRITE_TYPES]
        if writes:
            reasons.append("it sends commands or writes")
            findings.append(
                {
                    "claim": f"Sender {ip}:{port} sent {writes[0]['msg']['msg_type']}.",
                    "citations": [f"msg:{writes[0]['id']}"],
                }
            )
        spoofed = [p for p in ps if p["msg"]["sys_id"] in known_sys]
        if spoofed:
            reasons.append("it uses the sys_id of a configured system")
            findings.append(
                {
                    "claim": (
                        f"Sender {ip}:{port} uses sys_id {spoofed[0]['msg']['sys_id']}, which a "
                        "configured endpoint also uses."
                    ),
                    "citations": [f"msg:{spoofed[0]['id']}"] + ([stats_ref] if stats_ref else []),
                }
            )
        row = flood_rows.get((ip, port))
        if row is not None and stats_ref and int(row.get("flood_s", 0)) >= sustained_s:
            reasons.append("it keeps up a flood")
            findings.append(
                {
                    "claim": (
                        f"Sender {ip}:{port} sent at least {stats['flood_rate_per_s']} messages "
                        f"per second for {row['flood_s']} consecutive seconds."
                    ),
                    "citations": [stats_ref, f"msg:{ps[0]['id']}"],
                }
            )
        if reasons:
            blocking.append(f"{ip}:{port} ({'; '.join(reasons)})")
    if blocking:
        recommendation = "block_sender"
        rationale = "An outside sender attacks the drone: " + ", ".join(blocking) + "."
    elif outside:
        recommendation = "monitor"
        rationale = (
            "An outside sender is present but only reads, at a low rate, with its own sys_id; "
            "nothing justifies a block, but an analyst should confirm what it is."
        )
    else:
        recommendation = "dismiss"
        rationale = "Every evidence packet comes from a configured drone or GCS endpoint."
        if packets and evidence_ref:
            findings.append(
                {
                    "claim": "Every evidence packet comes from a configured endpoint.",
                    "citations": [evidence_ref, f"msg:{packets[0]['id']}"]
                    + ([stats_ref] if stats_ref else []),
                }
            )
    return {
        "summary": (
            f"{alert['attack_type']} alert on drone {alert['drone_id']}: "
            f"reference analyst recommends {recommendation}."
        ),
        "findings": findings,
        "recommendation": recommendation,
        "confidence": "medium",
        "rationale": rationale,
    }


FREE = Usage()  # no tokens: the reference analyst is code, so its runs report no LLM usage


def reference_script(req: LlmRequest, _n: int) -> LlmResponse:
    if req.purpose in ("analyze", "revise"):
        return json_reply(analyse(req), usage=FREE, model="reference-1", provider="reference")
    return reply(
        "The evidence collected by Sentinel is sufficient.",
        usage=FREE,
        model="reference-1",
        provider="reference",
    )
