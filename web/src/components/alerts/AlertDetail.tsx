"use client";

import { useEffect, useMemo, useState } from "react";

import { isClosed, liveRunsFor, mergeSteps, toAlert } from "@/lib/alerts/view";
import type { SentinelApi } from "@/lib/api/sentinel";
import type { Role } from "@/lib/auth/types";
import { useLive } from "@/lib/data/LiveProvider";
import type { AgentStep, Alert } from "@/lib/data/types";
import { useApiData } from "@/lib/hooks/useApiData";

import { AgentTimeline } from "../agent/AgentTimeline";
import { ComponentLinks } from "../anatomy/ComponentLinks";
import { Citation } from "../agent/Inspect";
import { Badge } from "../ui/Badge";
import { ATTACK_LABEL, STATUS } from "../ui/labels";
import { ActionPanel } from "./ActionPanel";
import { ChatBox } from "./ChatBox";
import { ShapBars } from "./ShapBars";

const utc = (ts: number) => new Date(ts * 1000).toISOString().replace("T", " ").slice(0, 23);

function useNow(everyMs: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const h = setInterval(() => setNow(Date.now()), everyMs);
    return () => clearInterval(h);
  }, [everyMs]);
  return now;
}

function Section({
  title,
  id,
  children,
}: {
  title: string;
  id: string;
  children: React.ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="border-t border-line pt-4">
      <h3 id={id} className="mb-3 font-display text-base font-semibold">
        {title}
      </h3>
      {children}
    </section>
  );
}

interface RunData {
  runId: string;
  mode: "investigation" | "chat";
  startedAt: number;
  steps: AgentStep[];
}

/**
 * One alert: what was detected and why (score, SHAP, evidence), the Sentinel agent's investigation as it runs,
 * the actions a person may take, and the chat. The backend's data is merged with the live feed, so the page
 * moves as the investigation does.
 */
export function AlertDetail({
  api,
  alertId,
  role,
}: {
  api: SentinelApi;
  alertId: string;
  role: Role;
}) {
  const now = useNow(15_000);
  const liveAlert = useLive((s) => s.alerts[alertId]);
  const liveRuns = useLive((s) => s.runs);
  const liveIds = useMemo(() => liveRunsFor(alertId, liveRuns), [alertId, liveRuns]);

  const loaded = useApiData(`alert:${alertId}`, (a) => a.getAlert(alertId));
  const evidence = useApiData(`evidence:${alertId}`, (a) => a.alertEvidence(alertId));
  const alert: Alert | undefined = liveAlert ?? (loaded.data ? toAlert(loaded.data) : undefined);
  // Reload the workflow data whenever the alert's status moves (an approval appears or is decided).
  const statusKey = `${alertId}:${alert?.status ?? ""}`;
  const approvals = useApiData(`approvals:${statusKey}`, (a) =>
    a.listApprovals({ alert_id: alertId, limit: 50 }),
  );
  const blocks = useApiData(`blocks:${statusKey}`, (a) => a.listBlocks({ limit: 200 }));
  const runs = useApiData(`runs:${alertId}:${liveIds.length}`, async (a) => {
    const page = await a.listRuns({ alert_id: alertId, limit: 50 });
    return Promise.all(
      page.items.map(async (r): Promise<RunData> => ({
        runId: r.run_id,
        mode: r.mode,
        startedAt: r.started_at,
        steps: await a.runSteps(r.run_id),
      })),
    );
  });

  const allRuns = useMemo(() => {
    const by = new Map<string, RunData>();
    for (const r of runs.data ?? []) by.set(r.runId, r);
    for (const id of liveIds) {
      const steps = liveRuns[id] ?? [];
      const prev = by.get(id);
      by.set(id, {
        runId: id,
        mode: prev?.mode ?? steps[0]?.mode ?? "investigation",
        startedAt: prev?.startedAt ?? steps[0]?.ts ?? 0,
        steps: mergeSteps(prev?.steps, steps),
      });
    }
    return [...by.values()].sort((a, b) => a.startedAt - b.startedAt);
  }, [runs.data, liveIds, liveRuns]);
  const investigations = allRuns.filter((r) => r.mode === "investigation");
  const chats = allRuns.filter((r) => r.mode === "chat");
  const alertBlocks = (blocks.data?.items ?? []).filter((b) => b.alert_id === alertId);

  if (!alert) {
    return (
      <p className="p-5 text-sm text-ink-muted" role="status">
        {loaded.error
          ? `This alert could not be loaded: ${loaded.error.message}`
          : "Loading the alert…"}
      </p>
    );
  }

  const status = STATUS[alert.status];
  const refresh = () => {
    approvals.reload();
    blocks.reload();
    loaded.reload();
  };

  return (
    <article
      className="flex flex-col gap-4 p-4 sm:p-5"
      aria-labelledby="alert-title"
      data-testid="alert-detail"
    >
      <header className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 id="alert-title" className="font-display text-xl font-semibold">
            {ATTACK_LABEL[alert.attack_type]} · drone {alert.drone_id}
          </h2>
          <Badge tone={status.tone} icon={status.icon}>
            <span data-testid="alert-status">{status.label}</span>
          </Badge>
        </div>
        <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm sm:grid-cols-4">
          <div>
            <dt className="text-ink-subtle">Score</dt>
            <dd className="tabular font-mono">{alert.score.toFixed(2)}</dd>
          </div>
          <div>
            <dt className="text-ink-subtle">Time (UTC)</dt>
            <dd className="tabular font-mono text-[13px]">{utc(alert.ts).slice(11)}</dd>
          </div>
          <div>
            <dt className="text-ink-subtle">Model</dt>
            <dd className="break-all font-mono text-[13px]">{alert.model_version}</dd>
          </div>
          <div>
            <dt className="text-ink-subtle">Components</dt>
            <dd className="text-[13px]">
              <ComponentLinks
                components={alert.affected_components}
                attackType={alert.attack_type}
              />
            </dd>
          </div>
        </dl>
      </header>

      <Section title="Why the model flagged it" id="shap-title">
        <ShapBars features={alert.shap_top_features} />
      </Section>

      <Section title={`Evidence (${alert.evidence_msg_ids.length})`} id="evidence-title">
        <div
          className="overflow-x-auto"
          role="region"
          aria-labelledby="evidence-title"
          tabIndex={0}
        >
          <table className="w-full min-w-[30rem] text-left text-sm" data-testid="evidence">
            <thead className="text-ink-subtle">
              <tr>
                <th className="py-1 pr-3 font-medium">Message</th>
                <th className="py-1 pr-3 font-medium">Time</th>
                <th className="py-1 pr-3 font-medium">Sender</th>
                <th className="py-1 pr-3 font-medium">Type</th>
                <th className="py-1 font-medium">Signed</th>
              </tr>
            </thead>
            <tbody className="font-mono text-[13px]">
              {alert.evidence_msg_ids.map((id) => {
                const m = evidence.data?.find((e) => e.id === id)?.msg;
                return (
                  <tr key={id} className="border-t border-line/60">
                    <td className="py-1 pr-3">
                      <Citation id={id} />
                    </td>
                    <td className="py-1 pr-3">{m ? utc(m.ts).slice(11) : "—"}</td>
                    <td className="py-1 pr-3">
                      {m ? `${m.src_ip}:${m.src_port} / ${m.sys_id}` : "not stored"}
                    </td>
                    <td className="py-1 pr-3">{m?.msg_type ?? "—"}</td>
                    <td className="py-1">{m ? (m.signed ? "yes" : "no") : "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Section>

      <Section title="Actions" id="actions-title">
        <ActionPanel
          api={api}
          alert={alert}
          role={role}
          approvals={approvals.data?.items ?? []}
          blocks={alertBlocks}
          now={now}
          onChanged={refresh}
        />
      </Section>

      <Section title="Sentinel investigation" id="agent-title">
        {investigations.length === 0 ? (
          <p className="text-sm text-ink-muted">
            {isClosed(alert.status)
              ? "No investigation was recorded for this alert."
              : "The agent starts investigating shortly after an alert arrives."}
          </p>
        ) : (
          investigations.map((r) => (
            <AgentTimeline key={r.runId} steps={r.steps} label="Investigation steps" />
          ))
        )}
      </Section>

      <Section title="Ask Sentinel" id="chat-title">
        <ChatBox api={api} alertId={alertId} runs={chats} mock={api.kind === "mock"} />
      </Section>
    </article>
  );
}
