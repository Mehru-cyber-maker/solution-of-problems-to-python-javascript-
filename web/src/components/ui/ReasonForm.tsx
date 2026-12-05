"use client";

import { useId, useState, type FormEvent, type ReactNode } from "react";

import { ApiError, REASON_MAX, reasonProblem } from "@/lib/api/sentinel";
import { useOffline } from "@/lib/data/LiveProvider";

/**
 * A decision that needs a written reason (CLAUDE.md: every approval, rejection and status change is audited
 * with actor and reason). Checks the reason like the backend does, then shows the server's answer on failure.
 */
export function ReasonForm({
  title,
  confirm,
  tone = "normal",
  onSubmit,
  onCancel,
  children,
  testId,
}: {
  title: string;
  confirm: string;
  tone?: "normal" | "danger";
  onSubmit: (reason: string) => Promise<unknown>;
  onCancel: () => void;
  children?: ReactNode;
  testId?: string;
}) {
  const id = useId();
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const offline = useOffline();

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const problem = reasonProblem(reason);
    if (problem) {
      setError(problem);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onSubmit(reason.trim());
    } catch (err) {
      setError(
        err instanceof ApiError
          ? `${err.detail} (HTTP ${err.status})`
          : err instanceof Error
            ? err.message
            : "Something went wrong.",
      );
      setBusy(false);
    }
  };

  return (
    <form
      onSubmit={(e) => void submit(e)}
      className="mt-3 flex flex-col gap-2 rounded-control border border-line bg-sunken/60 p-3"
      aria-label={title}
      data-testid={testId}
      noValidate
    >
      <label htmlFor={`${id}-reason`} className="text-sm font-medium">
        {title}: reason (recorded in the audit log)
      </label>
      <textarea
        id={`${id}-reason`}
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        maxLength={REASON_MAX}
        rows={2}
        required
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-error` : undefined}
        className="rounded-control border border-line bg-bg px-3 py-2 text-sm text-ink placeholder:text-ink-subtle"
        placeholder="Why?"
        autoFocus
      />
      {children}
      {error ? (
        <p id={`${id}-error`} role="alert" className="text-sm text-malicious">
          {error}
        </p>
      ) : null}
      {offline ? (
        <p className="text-sm text-warning" data-testid="offline-note">
          Offline: this waits until the backend is back.
        </p>
      ) : null}
      <div className="flex flex-wrap gap-2">
        <button
          type="submit"
          disabled={busy || offline !== null}
          className={`btn font-medium ${
            tone === "danger"
              ? "border-malicious/60 text-malicious"
              : "border-normal/60 text-normal"
          }`}
        >
          {busy ? "Sending…" : confirm}
        </button>
        <button type="button" className="btn" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
      </div>
    </form>
  );
}
