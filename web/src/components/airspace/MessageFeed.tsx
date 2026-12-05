"use client";

import { useId, useMemo, useState } from "react";

import type { MessageEnvelope } from "@/lib/data/types";

import { Icon } from "../ui/Icon";
import { VirtualList } from "../ui/VirtualList";
import { utcTime } from "./labels";

const ROW = 36;

export interface FeedFilter {
  drone: number | null;
  type: string | null;
  maliciousOnly: boolean;
}

export function filterMessages(
  messages: readonly MessageEnvelope[],
  filter: FeedFilter,
  isBad: (env: MessageEnvelope) => boolean,
): MessageEnvelope[] {
  const out: MessageEnvelope[] = [];
  // Newest first.
  for (let i = messages.length - 1; i >= 0; i--) {
    const env = messages[i];
    if (!env) continue;
    if (filter.drone !== null && env.msg.drone_id !== filter.drone) continue;
    if (filter.type !== null && env.msg.msg_type !== filter.type) continue;
    if (filter.maliciousOnly && !isBad(env)) continue;
    out.push(env);
  }
  return out;
}

/**
 * The live message feed beside the scene: the last 2,000 messages, newest first, virtualised, with filters
 * for drone, message type and malicious only. Each row opens the packet inspector (the keyboard route to it).
 */
export function MessageFeed({
  messages,
  isBad,
  drones,
  paused,
  onSelect,
  selectedId,
}: {
  messages: readonly MessageEnvelope[];
  isBad: (env: MessageEnvelope) => boolean;
  drones: number[];
  paused: boolean;
  onSelect: (env: MessageEnvelope) => void;
  selectedId: string | null;
}) {
  const ids = useId();
  const [filter, setFilter] = useState<FeedFilter>({
    drone: null,
    type: null,
    maliciousOnly: false,
  });
  const types = useMemo(() => [...new Set(messages.map((m) => m.msg.msg_type))].sort(), [messages]);
  const rows = useMemo(() => filterMessages(messages, filter, isBad), [messages, filter, isBad]);
  const select = "h-10 rounded-control border border-line bg-sunken px-2 text-sm text-ink";

  return (
    <section className="glass flex min-h-0 flex-col p-4" aria-labelledby={`${ids}-title`}>
      <div className="flex items-center gap-2">
        <h2 id={`${ids}-title`} className="font-display text-lg font-semibold">
          Message feed
        </h2>
        {paused ? (
          <span className="inline-flex items-center gap-1 text-xs text-warning">
            <Icon name="pause" width={14} height={14} /> paused
          </span>
        ) : null}
      </div>
      <div className="mt-3 grid grid-cols-2 gap-2" role="group" aria-label="Feed filters">
        <div className="flex flex-col gap-1">
          <label htmlFor={`${ids}-drone`} className="text-xs text-ink-muted">
            Drone
          </label>
          <select
            id={`${ids}-drone`}
            className={select}
            value={filter.drone ?? ""}
            onChange={(e) =>
              setFilter((f) => ({
                ...f,
                drone: e.target.value === "" ? null : Number(e.target.value),
              }))
            }
          >
            <option value="">All drones</option>
            {drones.map((d) => (
              <option key={d} value={d}>
                Drone {d}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={`${ids}-type`} className="text-xs text-ink-muted">
            Message type
          </label>
          <select
            id={`${ids}-type`}
            className={select}
            value={filter.type ?? ""}
            onChange={(e) =>
              setFilter((f) => ({ ...f, type: e.target.value === "" ? null : e.target.value }))
            }
          >
            <option value="">All types</option>
            {types.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </div>
        <label className="col-span-2 inline-flex min-h-10 items-center gap-2 text-sm">
          <input
            type="checkbox"
            className="h-4 w-4 accent-[var(--color-malicious)]"
            checked={filter.maliciousOnly}
            onChange={(e) => setFilter((f) => ({ ...f, maliciousOnly: e.target.checked }))}
          />
          Malicious only
        </label>
      </div>
      <p className="mt-1 text-xs text-ink-subtle" aria-live="off" data-testid="feed-count">
        {rows.length.toLocaleString("en-GB")} of the last {messages.length.toLocaleString("en-GB")}{" "}
        messages
      </p>
      <div
        className="mt-2 grid grid-cols-[6.5rem_2rem_minmax(0,1fr)_1.25rem] gap-2 px-2 text-xs text-ink-subtle"
        aria-hidden="true"
      >
        <span>Time (UTC)</span>
        <span>Drone</span>
        <span>Type · sender</span>
        <span />
      </div>
      <VirtualList
        items={rows}
        rowHeight={ROW}
        getKey={(m) => m.id}
        label="Messages, newest first"
        className="mt-1 h-[22rem] lg:h-auto lg:min-h-0 lg:flex-1"
        testId="feed-list"
        renderRow={(env) => {
          const bad = isBad(env);
          const m = env.msg;
          return (
            <button
              type="button"
              onClick={() => onSelect(env)}
              aria-current={selectedId === env.id ? "true" : undefined}
              data-msg-ref={env.id}
              data-malicious={bad ? "true" : "false"}
              className={`grid h-full w-full grid-cols-[6.5rem_2rem_minmax(0,1fr)_1.25rem] items-center gap-2 rounded px-2 text-left font-mono text-[12.5px] hover:bg-glass aria-[current=true]:bg-glass-strong ${
                bad ? "text-malicious" : "text-ink-muted"
              }`}
            >
              <span className="tabular">{utcTime(m.ts)}</span>
              <span>D{m.drone_id}</span>
              <span className="truncate">
                {m.msg_type} · {m.src_port}/{m.sys_id}
              </span>
              <span>
                {bad ? <Icon name="warning" width={15} height={15} title="Malicious" /> : null}
              </span>
            </button>
          );
        }}
      />
    </section>
  );
}
