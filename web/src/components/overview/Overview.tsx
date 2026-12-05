"use client";

import { useMemo } from "react";
import { useShallow } from "zustand/react/shallow";

import { useLive } from "@/lib/data/LiveProvider";
import type { AgentStep, Alert } from "@/lib/data/types";

import { Badge } from "../ui/Badge";
import { Icon, type IconName } from "../ui/Icon";
import { ATTACK_LABEL, STATUS } from "../ui/labels";

const utc = (ts: number) => new Date(ts * 1000).toISOString().slice(11, 23);

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="glass p-4">
      <div className="text-sm text-ink-muted">{label}</div>
      <div className="tabular mt-1 font-display text-3xl font-semibold tracking-tight">{value}</div>
      {hint ? <div className="mt-1 text-xs text-ink-subtle">{hint}</div> : null}
    </div>
  );
}

const STEP_ICON: Partial<Record<AgentStep["kind"], IconName>> = {
  thought: "dot",
  tool_call: "plug",
  tool_result: "check",
  analysis: "graph",
  decision: "shield",
  approval_request: "user",
  report: "reports",
  final: "check",
};

export function Overview() {
  const { rate, total, dropped, lost, connection } = useLive(
    useShallow((s) => ({
      rate: s.messageRate,
      total: s.totalMessages,
      dropped: s.dropped,
      lost: s.lostFrames,
      connection: s.connection,
    })),
  );
  const alertMap = useLive((s) => s.alerts);
  const runs = useLive((s) => s.runs);
  const messages = useLive((s) => s.messages);

  const alerts = useMemo(() => Object.values(alertMap).sort((a, b) => b.ts - a.ts), [alertMap]);
  const flagged = useMemo(() => new Set(alerts.flatMap((a) => a.evidence_msg_ids)), [alerts]);
  const open = alerts.filter((a) => a.status !== "resolved" && a.status !== "dismissed").length;
  const latestRun = useMemo(() => {
    const all = Object.values(runs);
    return all.sort((a, b) => (b[0]?.ts ?? 0) - (a[0]?.ts ?? 0))[0] ?? [];
  }, [runs]);
  const active = Object.values(runs).filter((r) => !r.some((s) => s.kind === "final")).length;
  const recent = messages.slice(-8).reverse();

  return (
    <div className="mx-auto flex max-w-[1240px] flex-col gap-4">
      <section aria-label="Live counters" className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat
          label="Messages per second"
          value={connection === "open" ? Math.round(rate).toString() : "–"}
          hint="last second"
        />
        <Stat
          label="Messages received"
          value={total.toLocaleString("en-GB")}
          hint={`server dropped ${dropped}, frames lost ${lost}`}
        />
        <Stat label="Open alerts" value={open.toString()} hint={`${alerts.length} this session`} />
        <Stat
          label="Investigations running"
          value={active.toString()}
          hint={`${Object.keys(runs).length} started`}
        />
      </section>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.1fr)_minmax(0,0.9fr)]">
        <section className="glass p-4 sm:p-5" aria-labelledby="alerts-title">
          <h2 id="alerts-title" className="font-display text-lg font-semibold">
            Recent alerts
          </h2>
          {alerts.length === 0 ? (
            <p className="mt-3 text-sm text-ink-muted">
              No alerts yet. In mock mode the first attack starts 6 s after sign-in.
            </p>
          ) : (
            <ul className="mt-3 flex flex-col gap-2" data-testid="alert-list">
              {alerts.slice(0, 6).map((a) => (
                <AlertRow key={a.alert_id} alert={a} />
              ))}
            </ul>
          )}
        </section>

        <section className="glass p-4 sm:p-5" aria-labelledby="agent-title">
          <h2 id="agent-title" className="font-display text-lg font-semibold">
            Latest investigation
          </h2>
          {latestRun.length === 0 ? (
            <p className="mt-3 text-sm text-ink-muted">
              The Sentinel agent starts when an alert arrives.
            </p>
          ) : (
            <ol className="mt-3 flex flex-col gap-2.5" data-testid="agent-steps">
              {latestRun.map((s) => (
                <li key={s.step_id} className="flex gap-3 text-sm">
                  <Icon
                    name={STEP_ICON[s.kind] ?? "dot"}
                    className="mt-0.5 shrink-0 text-ink-subtle"
                  />
                  <div className="min-w-0">
                    <span className="mr-2 font-mono text-xs text-ink-subtle">{s.kind}</span>
                    {/* Agent text is untrusted data: rendered as text, never as markup. */}
                    <span className="break-words text-ink-muted">{s.summary}</span>
                  </div>
                </li>
              ))}
            </ol>
          )}
        </section>
      </div>

      <section className="glass p-4 sm:p-5" aria-labelledby="feed-title">
        <h2 id="feed-title" className="font-display text-lg font-semibold">
          Message feed
        </h2>
        {/* Focusable so keyboard users can scroll the table sideways on narrow screens (WCAG 2.1.1). */}
        <div
          className="mt-3 overflow-x-auto"
          role="region"
          aria-labelledby="feed-title"
          tabIndex={0}
        >
          <table className="w-full min-w-[36rem] text-left text-sm">
            <thead className="text-ink-subtle">
              <tr>
                <th className="py-1.5 pr-3 font-medium">Time (UTC)</th>
                <th className="py-1.5 pr-3 font-medium">Drone</th>
                <th className="py-1.5 pr-3 font-medium">Type</th>
                <th className="py-1.5 pr-3 font-medium">Sender</th>
                <th className="py-1.5 font-medium">Flag</th>
              </tr>
            </thead>
            <tbody className="font-mono text-[13px]">
              {recent.map(({ id, msg }) => {
                const bad = flagged.has(id);
                return (
                  <tr
                    key={id}
                    className={`border-t border-line ${bad ? "text-malicious" : "text-ink-muted"}`}
                  >
                    <td className="tabular py-1.5 pr-3 whitespace-nowrap">{utc(msg.ts)}</td>
                    <td className="py-1.5 pr-3">{msg.drone_id}</td>
                    <td className="py-1.5 pr-3">{msg.msg_type}</td>
                    <td className="py-1.5 pr-3 whitespace-nowrap">
                      {msg.src_ip}:{msg.src_port} · sys {msg.sys_id}
                    </td>
                    <td className="py-1.5">
                      {bad ? (
                        <span className="inline-flex items-center gap-1">
                          <Icon name="warning" width={14} height={14} /> evidence
                        </span>
                      ) : (
                        <span className="text-ink-subtle">–</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

function AlertRow({ alert }: { alert: Alert }) {
  const st = STATUS[alert.status];
  const rule = alert.model_version.startsWith("rule-");
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-control border border-line bg-glass px-3 py-2.5">
      <Icon name="alerts" className="text-malicious" />
      <span className="font-medium">{ATTACK_LABEL[alert.attack_type]}</span>
      <span className="text-sm text-ink-muted">drone {alert.drone_id}</span>
      <span className="tabular text-sm text-ink-muted">score {alert.score.toFixed(2)}</span>
      <span className="text-xs text-ink-subtle">{rule ? "fast-path rule" : "model"}</span>
      <span className="ml-auto">
        <Badge tone={st.tone} icon={st.icon}>
          {st.label}
        </Badge>
      </span>
    </li>
  );
}
