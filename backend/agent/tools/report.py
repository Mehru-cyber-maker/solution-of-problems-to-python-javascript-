"""Deterministic Markdown investigation reports (``generate_report``).

Every fact in the report comes from stored data (alert, evidence messages, traffic statistics,
approvals) and cites it (``msg:<id>``). The agent's own text goes into one clearly labelled section,
quoted as written; the Phase 5 citation checker verifies it. The web UI must render reports as
Markdown without raw HTML.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from agent.tools.schemas import InvestigationNotes, TrafficStatsResult
from app.api.schemas import ApprovalOut
from dronenet_common import Alert, WsMessage

MAX_EVIDENCE_ROWS = 20


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] + "Z"


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def default_title(alert: Alert) -> str:
    return f"{alert.attack_type.value} on drone {alert.drone_id} at {iso(alert.ts)}"


def render_report(
    *,
    title: str,
    alert: Alert,
    evidence: Sequence[WsMessage],
    stats: TrafficStatsResult,
    approvals: Sequence[ApprovalOut],
    decision: str | None,
    analysis: str,
    generated_at: float,
    actor: str,
    investigation: InvestigationNotes | None = None,
) -> str:
    lines = [
        f"# {_cell(title)}",
        "",
        f"Generated {iso(generated_at)} by `{_cell(actor)}`.",
        "",
        "## Alert",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Alert ID | `{alert.alert_id}` |",
        f"| Time | {iso(alert.ts)} |",
        f"| Drone | {alert.drone_id} |",
        f"| Attack type | {alert.attack_type.value} |",
        f"| Score | {alert.score:.3f} |",
        f"| Model | `{_cell(alert.model_version)}` |",
        f"| Status | {alert.status.value} |",
        f"| Affected components | {', '.join(alert.affected_components) or 'none'} |",
        "",
        f"## Evidence ({len(alert.evidence_msg_ids)} message(s) cited by the alert)",
        "",
    ]
    if evidence:
        lines += [
            "| Message | Time | Source | sys_id | Type | Signed |",
            "|---|---|---|---|---|---|",
        ]
        for e in evidence[:MAX_EVIDENCE_ROWS]:
            m = e.msg
            lines.append(
                f"| msg:{e.id} | {iso(m.ts)} | {m.src_ip}:{m.src_port} | {m.sys_id} "
                f"| {_cell(m.msg_type)} | {'yes' if m.signed else 'no'} |"
            )
        if len(evidence) > MAX_EVIDENCE_ROWS:
            lines.append(f"\n{len(evidence) - MAX_EVIDENCE_ROWS} more not shown.")
    else:
        lines.append("None of the cited messages are stored (retention or not yet persisted).")

    lines += ["", "## Model explanation (top SHAP features)", ""]
    if alert.shap_top_features:
        lines += ["| Feature | SHAP value |", "|---|---|"]
        lines += [f"| {_cell(f)} | {v:+.4f} |" for f, v in alert.shap_top_features]
    else:
        lines.append("No SHAP values (fast-path rule alert).")

    span = stats.until - stats.since
    lines += [
        "",
        f"## Traffic in the {span:.0f} s before the alert (drone {alert.drone_id})",
        "",
        f"{stats.total_messages} messages ({stats.rate_per_s:.1f}/s), "
        f"{stats.unsigned_commands} unsigned command(s).",
        "",
    ]
    if stats.endpoints:
        lines += [
            "| Source | sys_ids | Messages | Unsigned commands | Known |",
            "|---|---|---|---|---|",
        ]
        lines += [
            f"| {e.src_ip}:{e.src_port} | {', '.join(map(str, e.sys_ids))} | {e.messages} "
            f"| {e.unsigned_commands} | {'yes' if e.known else 'NO'} |"
            for e in stats.endpoints
        ]

    lines += ["", "## Actions", ""]
    if approvals:
        for a in approvals:
            t = a.target
            lines.append(
                f"- `{a.action}` {t.src_ip}:{t.src_port} sys_id {t.sys_id}: **{a.status}** "
                f"(requested by `{_cell(a.requested_by)}`, expires {iso(a.expires_at)})"
            )
    else:
        lines.append("No action requested.")
    if decision:
        lines.append(f"\nRecommended decision: **{decision}**.")

    lines += ["", "## Analysis", ""]
    if analysis.strip():
        lines.append("_Written by the agent; quoted as written._")
        lines.append("")
        lines += [f"> {line}" if line else ">" for line in analysis.strip().splitlines()]
    else:
        lines.append("No analysis provided (deterministic report).")
    if investigation is not None:
        lines += ["", *render_investigation(investigation)]
    return "\n".join(lines) + "\n"


def render_investigation(n: InvestigationNotes) -> list[str]:
    """The code-written section: provenance, checker, guardrails, cost (FR-44/46/50)."""
    if n.analysis_source == "llm":
        source = "the language model"
    else:
        source = f"the deterministic fallback ({_cell(n.degraded_reason or 'no LLM')})"
    lines = [
        "## Investigation",
        "",
        f"- Run `{n.run_id}`, prompt `{_cell(n.prompt_version)}`; analysis written by {source}.",
    ]
    if n.model_recommendation:
        lines.append(f"- Model recommendation: {n.model_recommendation}.")
    checked = f"{n.citations_checked} citation(s) and {n.numbers_checked} number(s)"
    if n.checker_ok:
        revised = " after one revision" if n.revised else ""
        lines.append(f"- Citation checker: passed{revised} ({checked} verified).")
    else:
        lines.append(
            f"- **Citation checker: {len(n.checker_problems)} unresolved problem(s)** "
            f"({checked} checked{', after one revision' if n.revised else ''}). "
            "These statements are not supported by the evidence:"
        )
        lines += [f"  - {_cell(p)}" for p in n.checker_problems[:20]]
    if n.guardrails:
        lines.append("- Guardrails applied:")
        lines += [f"  - {_cell(g)}" for g in n.guardrails]
    lines.append(f"- {_cell(n.cost_line)}")
    return lines
