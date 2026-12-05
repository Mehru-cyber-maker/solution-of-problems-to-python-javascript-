/**
 * Markdown investigation reports for the mock backend: the same layout as the backend's `generate_report`
 * (backend/agent/tools/report.py), so the Reports page and the PDF export are exercised on the real format.
 */
import type { ApprovalOut, WsMessage } from "@/lib/api/sentinel";

import type { Alert } from "../types";

export const MAX_EVIDENCE_ROWS = 20;
const COMMANDS = new Set(["COMMAND_LONG", "COMMAND_INT", "SET_MODE"]);

export const iso = (ts: number) => new Date(ts * 1000).toISOString().replace(/\.(\d{3})Z$/, ".$1Z");

const cell = (v: unknown) => String(v).replace(/\|/g, "\\|").replace(/\n/g, " ");

export interface EndpointStats {
  src_ip: string;
  src_port: number;
  sys_ids: number[];
  messages: number;
  unsigned_commands: number;
  known: boolean;
}

export interface ReportStats {
  since: number;
  until: number;
  total_messages: number;
  rate_per_s: number;
  unsigned_commands: number;
  endpoints: EndpointStats[];
}

/** Traffic statistics of a drone's link, as the agent's `get_traffic_stats` tool reports them. */
export function reportStats(
  messages: readonly WsMessage[],
  since: number,
  until: number,
  isKnown: (ip: string, port: number) => boolean,
): ReportStats {
  const by = new Map<string, EndpointStats>();
  let unsigned = 0;
  for (const { msg } of messages) {
    const key = `${msg.src_ip}:${msg.src_port}`;
    const e = by.get(key) ?? {
      src_ip: msg.src_ip,
      src_port: msg.src_port,
      sys_ids: [],
      messages: 0,
      unsigned_commands: 0,
      known: isKnown(msg.src_ip, msg.src_port),
    };
    e.messages++;
    if (!e.sys_ids.includes(msg.sys_id)) e.sys_ids.push(msg.sys_id);
    if (COMMANDS.has(msg.msg_type) && !msg.signed) {
      e.unsigned_commands++;
      unsigned++;
    }
    by.set(key, e);
  }
  const span = Math.max(1e-9, until - since);
  return {
    since,
    until,
    total_messages: messages.length,
    rate_per_s: messages.length / span,
    unsigned_commands: unsigned,
    endpoints: [...by.values()].sort((a, b) => b.messages - a.messages),
  };
}

export function defaultTitle(alert: Pick<Alert, "attack_type" | "drone_id" | "ts">): string {
  return `${alert.attack_type} on drone ${alert.drone_id} at ${iso(alert.ts)}`;
}

export function renderReport(r: {
  title: string;
  alert: Alert;
  evidence: readonly WsMessage[];
  stats: ReportStats;
  approvals: readonly ApprovalOut[];
  decision: string | null;
  analysis: string;
  generatedAt: number;
  actor: string;
  runId: string;
}): string {
  const { alert } = r;
  const lines = [
    `# ${cell(r.title)}`,
    "",
    `Generated ${iso(r.generatedAt)} by \`${cell(r.actor)}\`.`,
    "",
    "## Alert",
    "",
    "| Field | Value |",
    "|---|---|",
    `| Alert ID | \`${alert.alert_id}\` |`,
    `| Time | ${iso(alert.ts)} |`,
    `| Drone | ${alert.drone_id} |`,
    `| Attack type | ${alert.attack_type} |`,
    `| Score | ${alert.score.toFixed(3)} |`,
    `| Model | \`${cell(alert.model_version)}\` |`,
    `| Status | ${alert.status} |`,
    `| Affected components | ${alert.affected_components.join(", ") || "none"} |`,
    "",
    `## Evidence (${alert.evidence_msg_ids.length} message(s) cited by the alert)`,
    "",
  ];
  if (r.evidence.length > 0) {
    lines.push("| Message | Time | Source | sys_id | Type | Signed |", "|---|---|---|---|---|---|");
    for (const e of r.evidence.slice(0, MAX_EVIDENCE_ROWS)) {
      const m = e.msg;
      lines.push(
        `| msg:${e.id} | ${iso(m.ts)} | ${m.src_ip}:${m.src_port} | ${m.sys_id} | ${cell(m.msg_type)} | ${m.signed ? "yes" : "no"} |`,
      );
    }
  } else {
    lines.push("None of the cited messages are stored (retention or not yet persisted).");
  }

  lines.push("", "## Model explanation (top SHAP features)", "");
  if (alert.shap_top_features.length > 0) {
    lines.push("| Feature | SHAP value |", "|---|---|");
    for (const [f, v] of alert.shap_top_features) {
      lines.push(`| ${cell(f)} | ${v >= 0 ? "+" : ""}${v.toFixed(4)} |`);
    }
  } else {
    lines.push("No SHAP values (fast-path rule alert).");
  }

  const s = r.stats;
  lines.push(
    "",
    `## Traffic in the ${Math.round(s.until - s.since)} s before the alert (drone ${alert.drone_id})`,
    "",
    `${s.total_messages} messages (${s.rate_per_s.toFixed(1)}/s), ${s.unsigned_commands} unsigned command(s).`,
    "",
  );
  if (s.endpoints.length > 0) {
    lines.push(
      "| Source | sys_ids | Messages | Unsigned commands | Known |",
      "|---|---|---|---|---|",
    );
    for (const e of s.endpoints) {
      lines.push(
        `| ${e.src_ip}:${e.src_port} | ${e.sys_ids.join(", ")} | ${e.messages} | ${e.unsigned_commands} | ${e.known ? "yes" : "NO"} |`,
      );
    }
  }

  lines.push("", "## Actions", "");
  if (r.approvals.length > 0) {
    for (const a of r.approvals) {
      const t = a.target;
      lines.push(
        `- \`${a.action}\` ${t.src_ip}:${t.src_port} sys_id ${t.sys_id}: **${a.status}** (requested by \`${cell(a.requested_by)}\`, expires ${iso(a.expires_at)})`,
      );
    }
  } else {
    lines.push("No action requested.");
  }
  if (r.decision) lines.push("", `Recommended decision: **${r.decision}**.`);

  lines.push("", "## Analysis", "");
  if (r.analysis.trim()) {
    lines.push("_Written by the agent; quoted as written._", "");
    for (const line of r.analysis.trim().split("\n")) lines.push(line ? `> ${line}` : ">");
  } else {
    lines.push("No analysis provided (deterministic report).");
  }
  lines.push(
    "",
    "## Investigation",
    "",
    `- Run \`${r.runId}\`, prompt \`mock\`; analysis written by the mock data source (no language model).`,
    `- Citation checker: passed (${alert.evidence_msg_ids.length} citation(s) verified).`,
    "- Mock mode: no tokens used.",
  );
  return `${lines.join("\n")}\n`;
}
