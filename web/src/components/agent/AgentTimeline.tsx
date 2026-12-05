"use client";

import type { AgentStep } from "@/lib/data/types";

import { Icon, type IconName } from "../ui/Icon";
import { Cited } from "./Inspect";

const KIND: Record<AgentStep["kind"], { icon: IconName; label: string; tone: string }> = {
  thought: { icon: "dot", label: "Thought", tone: "text-ink-subtle" },
  tool_call: { icon: "plug", label: "Tool call", tone: "text-svc-ml" },
  tool_result: { icon: "check", label: "Tool result", tone: "text-svc-ml" },
  analysis: { icon: "graph", label: "Analysis", tone: "text-normal" },
  decision: { icon: "shield", label: "Decision", tone: "text-warning" },
  approval_request: { icon: "user", label: "Approval request", tone: "text-warning" },
  guardrail: { icon: "warning", label: "Guardrail", tone: "text-warning" },
  report: { icon: "reports", label: "Report", tone: "text-normal" },
  answer: { icon: "arrow", label: "Answer", tone: "text-normal" },
  error: { icon: "warning", label: "Error", tone: "text-malicious" },
  final: { icon: "check", label: "Finished", tone: "text-good" },
};

/** Tool calls and results are folded: the summary shows, the arguments and output open on request. */
const FOLDED: readonly AgentStep["kind"][] = ["tool_call", "tool_result"];

const time = (ts: number) => new Date(ts * 1000).toISOString().slice(11, 19);

/** Pretty JSON for display; the data is untrusted and is shown as text. */
function dataText(data: AgentStep["data"]): string {
  return JSON.stringify(data, (k, v: unknown) => (k === "mock" ? undefined : v), 2);
}

/**
 * One agent run's steps in order (CLAUDE.md: every step is streamed to the UI). Summaries are untrusted text
 * with `msg:` citations as buttons; tool calls fold away.
 */
export function AgentTimeline({ steps, label }: { steps: readonly AgentStep[]; label: string }) {
  const running = steps.length > 0 && !steps.some((s) => s.kind === "final");
  return (
    <ol className="flex flex-col gap-2" aria-label={label} data-testid="agent-timeline">
      {steps.map((s) => {
        const k = KIND[s.kind];
        const folded = FOLDED.includes(s.kind);
        return (
          <li
            key={s.step_id}
            className="grid grid-cols-[1.25rem_minmax(0,1fr)] gap-x-2 text-sm"
            data-kind={s.kind}
          >
            <Icon name={k.icon} width={18} height={18} className={`mt-0.5 ${k.tone}`} />
            <div className="min-w-0">
              <div className="flex flex-wrap items-baseline gap-x-2 text-xs text-ink-subtle">
                <span className={`font-medium ${k.tone}`}>{k.label}</span>
                <span className="font-mono">{s.node}</span>
                <span className="tabular">{time(s.ts)}</span>
              </div>
              {folded ? (
                <details className="group mt-0.5">
                  <summary className="cursor-pointer break-words text-ink-muted marker:text-ink-subtle">
                    <Cited text={s.summary} plain />
                  </summary>
                  <pre className="mt-1 max-h-60 overflow-auto rounded-control border border-line bg-sunken p-2 font-mono text-[12px] text-ink-muted">
                    {dataText(s.data)}
                  </pre>
                </details>
              ) : (
                <p className="mt-0.5 whitespace-pre-wrap break-words text-ink-muted">
                  <Cited text={stepText(s)} />
                </p>
              )}
            </div>
          </li>
        );
      })}
      {running ? (
        <li className="flex items-center gap-2 pl-7 text-xs text-ink-subtle">
          <span className="inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-normal motion-reduce:animate-none" />
          <span role="status">Sentinel is working…</span>
        </li>
      ) : null}
    </ol>
  );
}

/** An answer step carries the full text in `data.answer`; the summary is cut at 500 characters. */
function stepText(s: AgentStep): string {
  if (s.kind === "answer" && typeof s.data.answer === "string") return s.data.answer;
  return s.summary;
}
