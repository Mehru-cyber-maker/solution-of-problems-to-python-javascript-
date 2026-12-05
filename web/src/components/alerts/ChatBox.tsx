"use client";

import { useId, useState, type FormEvent } from "react";

import { ApiError, type SentinelApi } from "@/lib/api/sentinel";
import { useOffline } from "@/lib/data/LiveProvider";
import type { AgentStep } from "@/lib/data/types";

import { AgentTimeline } from "../agent/AgentTimeline";
import { Icon } from "../ui/Icon";

const QUESTION_MAX = 2_000;

/**
 * Chat with the Sentinel copilot about the alert on screen. Each question is one agent run; its steps arrive on
 * the live feed and show here as they come. The question is sent as data; the answer is shown as text.
 */
export function ChatBox({
  api,
  alertId,
  runs,
  mock,
}: {
  api: SentinelApi;
  alertId: string | null;
  /** The chat runs about this alert, oldest first, with their steps. */
  runs: readonly { runId: string; steps: readonly AgentStep[] }[];
  mock: boolean;
}) {
  const id = useId();
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const offline = useOffline();
  const [error, setError] = useState<string | null>(null);
  const [conversation, setConversation] = useState<string | null>(null);

  const ask = async (e: FormEvent) => {
    e.preventDefault();
    const q = question.trim();
    if (!q) return;
    setBusy(true);
    setError(null);
    try {
      const out = await api.chat({ question: q, alert_id: alertId, conversation_id: conversation });
      setConversation(out.conversation_id);
      setQuestion("");
    } catch (err) {
      setError(
        err instanceof ApiError
          ? `${err.detail} (HTTP ${err.status})`
          : "The agent did not answer.",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-3" data-testid="chat">
      {runs.length === 0 ? (
        <p className="text-sm text-ink-muted">
          Ask about this alert: who sent it, what the evidence shows, what to do next.
        </p>
      ) : (
        runs.map((r, i) => (
          <AgentTimeline key={r.runId} steps={r.steps} label={`Chat question ${i + 1}`} />
        ))
      )}
      <form onSubmit={(e) => void ask(e)} className="flex flex-col gap-2">
        <label htmlFor={`${id}-q`} className="sr-only">
          Question for Sentinel
        </label>
        <textarea
          id={`${id}-q`}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              e.currentTarget.form?.requestSubmit();
            }
          }}
          maxLength={QUESTION_MAX}
          rows={2}
          placeholder="Ask Sentinel… (Enter to send, Shift+Enter for a new line)"
          className="rounded-control border border-line bg-bg px-3 py-2 text-sm text-ink placeholder:text-ink-subtle"
        />
        {error ? (
          <p role="alert" className="text-sm text-malicious">
            {error}
          </p>
        ) : null}
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="submit"
            className="btn font-medium"
            disabled={busy || !question.trim() || offline !== null}
          >
            <Icon name="arrow" width={16} height={16} />
            {busy ? "Sentinel is answering…" : "Ask"}
          </button>
          {mock ? (
            <span className="text-xs text-ink-subtle">
              Mock mode: answers are built from the data by code, not by a language model.
            </span>
          ) : null}
        </div>
      </form>
    </div>
  );
}
