"""Deterministic analysis when the LLM is unavailable or the budget is spent (FR-46, NFR-11).

Built only from ledger values and formatted so the citation checker verifies it like a model's
analysis. It always recommends ``monitor``: Sentinel never requests a block on unreviewed ML output.
"""

from __future__ import annotations

from typing import Any

from agent.ledger import ALERT_REF, Ledger, Source


def _find(ledger: Ledger, tool: str, pred: Any = None) -> Source | None:
    for s in ledger.sources.values():
        if s.tool == tool and (pred is None or pred(s)):
            return s
    return None


def deterministic_analysis(ledger: Ledger, reason: str) -> dict[str, Any]:
    """``reason`` is not quoted in the text: it may hold numbers (token counts) that are not
    evidence, and the report's code-written Investigation section already states it."""
    del reason
    alert = ledger.sources[ALERT_REF].data
    findings: list[dict[str, Any]] = [
        {
            "claim": (
                f"The deployed model flagged {alert['attack_type']} on drone {alert['drone_id']} "
                f"with score {alert['score']}."
            ),
            "citations": [ALERT_REF],
        }
    ]
    shap = alert.get("shap_top_features") or []
    if shap:
        top = ", ".join(f"{name} ({value:+.4f})" for name, value in shap[:3])
        findings.append(
            {"claim": f"Top features behind the score: {top}.", "citations": [ALERT_REF]}
        )
    evidence = _find(ledger, "get_recent_packets", lambda s: "msg_ids" in s.args)
    stats = _find(ledger, "get_traffic_stats")
    if stats is not None and isinstance(stats.data, dict) and "error" not in stats.data:
        st = stats.data
        findings.append(
            {
                "claim": (
                    f"In the {stats.args.get('seconds')} s before the alert, drone "
                    f"{alert['drone_id']} carried {st['total_messages']} messages "
                    f"({st['rate_per_s']} per second) with {st['unsigned_commands']} unsigned "
                    "command(s)."
                ),
                "citations": [stats.ref],
            }
        )
        for e in st.get("endpoints") or []:
            if not e.get("known"):
                sys_ids = ", ".join(str(x) for x in e.get("sys_ids") or [])
                findings.append(
                    {
                        "claim": (
                            f"Sender {e['src_ip']}:{e['src_port']} (sys_id {sys_ids}) is not a "
                            f"configured drone or GCS endpoint; it sent {e['messages']} messages "
                            f"and {e['unsigned_commands']} unsigned command(s)."
                        ),
                        "citations": [stats.ref],
                    }
                )
    if evidence is not None and evidence.msg_ids:
        findings.append(
            {
                "claim": (
                    f"The alert cites {len(alert['evidence_msg_ids'])} evidence message(s); "
                    f"{len(evidence.msg_ids)} are stored and listed in the report."
                ),
                "citations": [ALERT_REF, evidence.ref, f"msg:{evidence.msg_ids[0]}"],
            }
        )
    anomaly = _find(ledger, "run_anomaly_model")
    if anomaly is not None and isinstance(anomaly.data, dict) and "decision" in anomaly.data:
        a = anomaly.data
        findings.append(
            {
                "claim": (
                    f"Re-scoring the alert window gave decision {a['decision'] or 'none'} "
                    f"(anomaly score {a['anomaly_score']})."
                ),
                "citations": [anomaly.ref],
            }
        )
    return {
        "summary": (
            f"Deterministic report for a {alert['attack_type']} alert on drone "
            f"{alert['drone_id']} (score {alert['score']}). The language model was not used; "
            "the reason is recorded in the Investigation section."
        ),
        "findings": findings,
        "recommendation": "monitor",
        "confidence": "low",
        "rationale": (
            "Without a reviewed model analysis Sentinel does not request a block. An analyst "
            "should review the evidence and decide."
        ),
    }
