"use client";

import { useEffect, useRef } from "react";

import { senderKey, type FlagSnapshot } from "@/lib/airspace/flags";
import { SYNTHETIC_ID_BASE } from "@/lib/data/mock/load";
import type { MessageEnvelope } from "@/lib/data/types";

import { Badge } from "../ui/Badge";
import { Icon } from "../ui/Icon";
import { ATTACK_LABEL } from "../ui/labels";
import { utcTime } from "./labels";

function verdict(env: MessageEnvelope, flags: FlagSnapshot | null) {
  if (!flags) return null;
  if (flags.evidence.includes(env.id)) return "Cited as evidence by an alert";
  const types = flags.attackTypes[senderKey(env.msg)];
  if (types && types.length > 0)
    return `Sender flagged: ${types.map((t) => ATTACK_LABEL[t].toLowerCase()).join(", ")}`;
  return null;
}

const show = (v: unknown): string => {
  if (v === null || v === undefined) return "null";
  if (typeof v === "string") return v;
  return JSON.stringify(v);
};

/**
 * The packet inspector: every decoded MAVLink field of one message and its `msg_ref` (the `mav:messages`
 * stream ID that alerts and the agent cite). Payload values are untrusted data and are shown as text only.
 */
export function PacketInspector({
  message,
  flags,
  mock,
  onClose,
}: {
  message: MessageEnvelope;
  flags: FlagSnapshot | null;
  mock: boolean;
  onClose: () => void;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  const opener = useRef<Element | null>(null);

  useEffect(() => {
    opener.current = document.activeElement;
    return () => {
      if (opener.current instanceof HTMLElement && opener.current.isConnected)
        opener.current.focus();
    };
  }, []);
  useEffect(() => heading.current?.focus(), [message.id]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const m = message.msg;
  const bad = verdict(message, flags);
  const synthetic = mock && Number(message.id.split("-")[1]) >= SYNTHETIC_ID_BASE;
  const rows: [string, string][] = [
    ["msg_ref", message.id],
    ["Time (UTC)", utcTime(m.ts)],
    ["Drone", String(m.drone_id)],
    ["Direction", m.direction.replaceAll("_", " ")],
    ["Sender", `${m.src_ip}:${m.src_port}`],
    ["sys_id / comp_id", `${m.sys_id} / ${m.comp_id}`],
    ["Destination port", String(m.dst_port)],
    ["Sequence", String(m.seq)],
    ["Message", `${m.msg_type} (${m.msg_id})`],
    ["Length", `${m.length} bytes`],
    ["Signed", m.signed ? "yes" : "no"],
  ];

  return (
    <section
      role="dialog"
      aria-modal="false"
      aria-labelledby="inspector-title"
      data-testid="packet-inspector"
      className="flex max-h-full flex-col overflow-hidden rounded-card border border-line bg-raised shadow-xl"
    >
      <header className="flex items-start gap-3 border-b border-line p-4">
        <div className="min-w-0 flex-1">
          <h2
            id="inspector-title"
            ref={heading}
            tabIndex={-1}
            className="font-display text-lg font-semibold outline-none"
          >
            {m.msg_type}
          </h2>
          <div className="mt-1 flex flex-wrap gap-2">
            {bad ? (
              <Badge tone="malicious" icon="warning">
                Malicious
              </Badge>
            ) : (
              <Badge tone="neutral" icon="dot">
                Normal
              </Badge>
            )}
            {synthetic ? (
              <Badge tone="neutral" icon="layers">
                Synthetic load
              </Badge>
            ) : null}
          </div>
          {bad ? <p className="mt-2 text-sm text-malicious">{bad}</p> : null}
        </div>
        <button
          type="button"
          onClick={onClose}
          className="btn-ghost -mr-1 -mt-1 shrink-0"
          aria-label="Close packet inspector"
        >
          <Icon name="close" />
        </button>
      </header>
      {/* Focusable so keyboard users can scroll a long payload (WCAG 2.1.1). */}
      <div className="overflow-y-auto p-4" tabIndex={0} role="region" aria-label="Packet fields">
        <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-sm">
          {rows.map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="text-ink-subtle">{k}</dt>
              <dd className="break-all font-mono text-[13px]" data-field={k}>
                {v}
              </dd>
            </div>
          ))}
        </dl>
        <h3 className="mt-5 text-sm font-semibold">Payload</h3>
        <dl className="mt-2 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-sm">
          {Object.entries(m.payload).map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="font-mono text-[13px] text-ink-subtle">{k}</dt>
              <dd className="break-all font-mono text-[13px]">{show(v)}</dd>
            </div>
          ))}
        </dl>
      </div>
    </section>
  );
}
