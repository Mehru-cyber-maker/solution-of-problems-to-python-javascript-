"use client";

import { useState } from "react";

import type { ApprovalOut, BlockOut, SentinelApi, SettableStatus } from "@/lib/api/sentinel";
import type { Role } from "@/lib/auth/types";
import { isClosed } from "@/lib/alerts/view";
import type { Alert } from "@/lib/data/types";

import { Badge } from "../ui/Badge";
import { Icon } from "../ui/Icon";
import { ReasonForm } from "../ui/ReasonForm";

const clock = (ts: number) => new Date(ts * 1000).toISOString().slice(11, 16);
const target = (t: ApprovalOut["target"]) => `${t.src_ip}:${t.src_port} · sys_id ${t.sys_id}`;
const minutesLeft = (ts: number, now: number) =>
  Math.max(0, Math.round((ts * 1000 - now) / 60_000));

type Form =
  | { kind: "approve" | "reject"; approval: ApprovalOut }
  | { kind: "request" }
  | { kind: "renew" | "unblock"; block: BlockOut }
  | { kind: "status"; status: SettableStatus };

const APPROVAL_TONE = {
  pending: { tone: "warning", icon: "shield", label: "Waiting for an admin" },
  approved: { tone: "good", icon: "check", label: "Approved" },
  rejected: { tone: "neutral", icon: "close", label: "Rejected" },
  expired: { tone: "neutral", icon: "pause", label: "Expired" },
} as const;

/**
 * What a person can do about an alert (CLAUDE.md "Agent rules", "Security baseline"):
 * - an admin approves or rejects a pending block (a reason is required; the four-eyes rule is the server's);
 * - an analyst (or admin) asks for a block; the target comes from the alert's evidence, never from text;
 * - an admin renews or lifts an active block;
 * - anyone changes the alert's status with a reason, except while an approval is pending.
 * The server decides; this panel only offers what the role may do and shows the server's answer.
 */
export function ActionPanel({
  api,
  alert,
  role,
  approvals,
  blocks,
  now,
  onChanged,
}: {
  api: SentinelApi;
  alert: Alert;
  role: Role;
  approvals: readonly ApprovalOut[];
  blocks: readonly BlockOut[];
  now: number;
  onChanged: () => void;
}) {
  const [form, setForm] = useState<Form | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const admin = role === "admin";
  const pending = approvals.filter((a) => a.status === "pending");
  const closed = isClosed(alert.status);
  const done = (message: string) => {
    setForm(null);
    setNotice(message);
    onChanged();
  };

  return (
    <div className="flex flex-col gap-3" data-testid="action-panel">
      {notice ? (
        <p role="status" className="text-sm text-good" data-testid="action-notice">
          <Icon name="check" width={16} height={16} className="mr-1 inline" />
          {notice}
        </p>
      ) : null}

      {approvals.length === 0 ? (
        <p className="text-sm text-ink-muted">No block has been requested for this alert.</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {approvals.map((a) => {
            const t = APPROVAL_TONE[a.status];
            return (
              <li
                key={a.id}
                className="rounded-control border border-line p-3 text-sm"
                data-testid="approval"
                data-status={a.status}
              >
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">Block sender</span>
                  <span className="font-mono text-[13px]">{target(a.target)}</span>
                  <Badge tone={t.tone} icon={t.icon}>
                    {t.label}
                  </Badge>
                </div>
                <p className="mt-1 text-ink-muted">
                  Requested by <span className="font-mono text-[12px]">{a.requested_by}</span> at{" "}
                  {clock(a.created_at)} UTC
                  {a.status === "pending"
                    ? ` · expires in ${minutesLeft(a.expires_at, now)} min`
                    : a.reason
                      ? ` · ${a.status}: “${a.reason}”`
                      : ""}
                </p>
                <p className="mt-1 text-ink-subtle">
                  Target taken from {a.evidence_msg_ids.length} evidence packet(s).
                </p>
                {a.status === "pending" && admin && form === null ? (
                  <div className="mt-2 flex flex-wrap gap-2">
                    <button
                      type="button"
                      className="btn border-good/60 font-medium text-good"
                      onClick={() => setForm({ kind: "approve", approval: a })}
                    >
                      <Icon name="check" width={16} height={16} /> Approve block
                    </button>
                    <button
                      type="button"
                      className="btn"
                      onClick={() => setForm({ kind: "reject", approval: a })}
                    >
                      <Icon name="close" width={16} height={16} /> Reject
                    </button>
                  </div>
                ) : null}
                {a.status === "pending" && !admin ? (
                  <p className="mt-2 text-xs text-ink-subtle">
                    Only an admin can approve or reject.
                  </p>
                ) : null}
                {form && "approval" in form && form.approval.id === a.id ? (
                  form.kind === "approve" ? (
                    <ReasonForm
                      title="Approve block"
                      confirm="Approve and block"
                      testId="approve-form"
                      onCancel={() => setForm(null)}
                      onSubmit={async (reason) => {
                        const out = await api.approve(a.id, reason);
                        done(
                          `Approved. ${target(a.target)} is blocked until ${clock(out.block?.expires_at ?? 0)} UTC.`,
                        );
                      }}
                    />
                  ) : (
                    <RejectForm
                      onCancel={() => setForm(null)}
                      onSubmit={async (reason, status) => {
                        await api.reject(a.id, reason, status);
                        done(`Rejected. The alert is now ${status}.`);
                      }}
                    />
                  )
                ) : null}
              </li>
            );
          })}
        </ul>
      )}

      {blocks.map((b) => (
        <div
          key={b.id}
          className="rounded-control border border-line p-3 text-sm"
          data-testid="block"
          data-status={b.status}
        >
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium">Block</span>
            <span className="font-mono text-[13px]">{target(b.match)}</span>
            {b.status === "active" ? (
              <Badge tone="good" icon="shield">
                Active · {minutesLeft(b.expires_at, now)} min left
              </Badge>
            ) : (
              <Badge tone="neutral" icon="pause">
                {b.status === "unblocked" ? "Lifted" : "Expired"}
              </Badge>
            )}
          </div>
          {b.status === "active" ? (
            <p className="mt-1 text-ink-muted">
              The sensor drops this sender&apos;s packets until {clock(b.expires_at)} UTC
              {b.renewals > 0 ? ` (renewed ${b.renewals}×)` : ""}.
            </p>
          ) : null}
          {b.status === "active" && admin && form === null ? (
            <div className="mt-2 flex flex-wrap gap-2">
              <button
                type="button"
                className="btn"
                onClick={() => setForm({ kind: "renew", block: b })}
              >
                <Icon name="reset" width={16} height={16} /> Renew 1 h
              </button>
              <button
                type="button"
                className="btn"
                onClick={() => setForm({ kind: "unblock", block: b })}
              >
                <Icon name="close" width={16} height={16} /> Unblock
              </button>
            </div>
          ) : null}
          {form && "block" in form && form.block.id === b.id ? (
            <ReasonForm
              title={form.kind === "renew" ? "Renew block" : "Lift block"}
              confirm={form.kind === "renew" ? "Renew" : "Unblock"}
              tone={form.kind === "unblock" ? "danger" : "normal"}
              onCancel={() => setForm(null)}
              onSubmit={async (reason) => {
                if (form.kind === "renew") {
                  const out = await api.renewBlock(b.id, reason);
                  done(`Renewed until ${clock(out.block.expires_at)} UTC.`);
                } else {
                  await api.unblock(b.id, reason);
                  done("Block lifted; the sensor forwards this sender again.");
                }
              }}
            />
          ) : null}
        </div>
      ))}

      {form === null ? (
        <div className="flex flex-wrap gap-2">
          {!closed && pending.length === 0 ? (
            <button
              type="button"
              className="btn"
              onClick={() => setForm({ kind: "request" })}
              data-testid="request-block"
            >
              <Icon name="shield" width={16} height={16} /> Request block
            </button>
          ) : null}
          {alert.status !== "awaiting_approval"
            ? (closed ? (["open"] as const) : (["resolved", "dismissed"] as const)).map((s) => (
                <button
                  key={s}
                  type="button"
                  className="btn"
                  onClick={() => setForm({ kind: "status", status: s })}
                >
                  <Icon
                    name={s === "open" ? "reset" : s === "resolved" ? "check" : "close"}
                    width={16}
                    height={16}
                  />
                  {s === "open" ? "Reopen" : s === "resolved" ? "Mark resolved" : "Dismiss"}
                </button>
              ))
            : null}
        </div>
      ) : null}
      {form?.kind === "request" ? (
        <ReasonForm
          title="Request block"
          confirm="Request approval"
          testId="request-form"
          onCancel={() => setForm(null)}
          onSubmit={async (reason) => {
            const out = await api.requestApproval(alert.alert_id, reason);
            done(
              out.outcome === "already_pending"
                ? "An approval for this sender is already waiting for an admin."
                : `Requested. An admin must approve blocking ${target(out.target)}.`,
            );
          }}
        />
      ) : null}
      {form?.kind === "status" ? (
        <ReasonForm
          title={form.status === "open" ? "Reopen alert" : `Mark ${form.status}`}
          confirm={
            form.status === "open" ? "Reopen" : form.status === "resolved" ? "Resolve" : "Dismiss"
          }
          onCancel={() => setForm(null)}
          onSubmit={async (reason) => {
            await api.setAlertStatus(alert.alert_id, form.status, reason);
            done(`The alert is now ${form.status}.`);
          }}
        />
      ) : null}
    </div>
  );
}

function RejectForm({
  onSubmit,
  onCancel,
}: {
  onSubmit: (reason: string, status: "open" | "dismissed") => Promise<void>;
  onCancel: () => void;
}) {
  const [status, setStatus] = useState<"open" | "dismissed">("open");
  return (
    <ReasonForm
      title="Reject block"
      confirm="Reject"
      tone="danger"
      testId="reject-form"
      onCancel={onCancel}
      onSubmit={(reason) => onSubmit(reason, status)}
    >
      <fieldset className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
        <legend className="sr-only">Afterwards the alert is</legend>
        {(["open", "dismissed"] as const).map((s) => (
          <label key={s} className="inline-flex items-center gap-2">
            <input
              type="radio"
              name="after-reject"
              value={s}
              checked={status === s}
              onChange={() => setStatus(s)}
            />
            {s === "open" ? "Keep the alert open" : "Dismiss the alert (false alarm)"}
          </label>
        ))}
      </fieldset>
    </ReasonForm>
  );
}
