"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import { senderKey } from "@/lib/airspace/flags";
import { useLive } from "@/lib/data/LiveProvider";
import type { MessageEnvelope } from "@/lib/data/types";
import { GraphState, type GraphNode } from "@/lib/graph/graph";
import { useReducedMotion } from "@/lib/hooks/useReducedMotion";
import { useRenderMode } from "@/lib/hooks/useRenderMode";

import { Badge } from "../ui/Badge";
import { Icon } from "../ui/Icon";
import { Graph2D } from "./Graph2D";
import { attackList, graphCaption, roleLabel } from "./labels";

// three.js and the force layout load only when the 3D view is used.
const Graph3D = dynamic(() => import("./Graph3D"), { ssr: false });

function touches(n: GraphNode, m: MessageEnvelope["msg"]): boolean {
  if (n.role === "sender") return senderKey(m) === n.endpoint;
  if (n.role === "drone") return m.drone_id === n.droneId;
  return true;
}

/**
 * Network graph (FR-51): every endpoint the proxy has seen and who it talks to, from the same live model as the
 * airspace. A list next to the graph carries the same information for keyboards and screen readers.
 */
export function GraphView() {
  const airspace = useLive((s) => s.airspace);
  const messages = useLive((s) => s.messages);
  const [graph] = useState(() => new GraphState());
  const data = useMemo(() => graph.sync(airspace), [graph, airspace]);
  const render = useRenderMode();
  const reduced = useReducedMotion();
  const [selected, setSelected] = useState<string | null>(null);
  const [rateVersion, setRateVersion] = useState(0);

  useEffect(() => {
    const h = setInterval(() => setRateVersion((v) => v + 1), 1_000);
    return () => clearInterval(h);
  }, []);

  const nodes = useMemo(
    () =>
      [...data.nodes].sort(
        (a, b) =>
          Number(b.flagged) - Number(a.flagged) ||
          ["gcs", "drone", "sender"].indexOf(a.role) - ["gcs", "drone", "sender"].indexOf(b.role) ||
          (a.droneId ?? 0) - (b.droneId ?? 0) ||
          (a.id < b.id ? -1 : 1),
      ),
    // Rates change in place; re-read them once a second.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [data, rateVersion],
  );
  const node = selected ? (data.nodes.find((n) => n.id === selected) ?? null) : null;
  const links = node ? data.links.filter((l) => l.from === node.id || l.to === node.id) : [];
  const recent = useMemo(
    () =>
      node
        ? messages
            .filter((m) => touches(node, m.msg))
            .slice(-6)
            .reverse()
        : [],
    [node, messages],
  );
  const flagged = data.nodes.filter((n) => n.flagged).length;
  const mode = render?.mode ?? null;

  return (
    <div className="mx-auto flex max-w-[1440px] flex-col gap-4 lg:grid lg:h-[calc(100dvh-7.5rem)] lg:grid-cols-[minmax(0,1fr)_22rem]">
      <section
        aria-labelledby="graph-title"
        className="glass relative flex min-h-0 flex-col overflow-hidden"
      >
        <header className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line p-3">
          <h2 id="graph-title" className="font-display text-lg font-semibold">
            Network graph
          </h2>
          <ul
            className="flex flex-wrap items-center gap-3 text-xs text-ink-muted"
            aria-label="Legend"
          >
            <li className="inline-flex items-center gap-1.5">
              <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
                <circle cx="6" cy="6" r="4.5" className="fill-normal" />
              </svg>
              Drone / ground station
            </li>
            <li className="inline-flex items-center gap-1.5">
              <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
                <path d="M6 1.5l4.8 8.5H1.2z" className="fill-malicious" />
              </svg>
              ⚠ Flagged sender
            </li>
          </ul>
          <span className="tabular text-xs text-ink-muted" data-testid="graph-stats">
            {data.nodes.length} nodes · {data.links.length} links · {flagged} flagged
          </span>
          {flagged > 0 ? (
            <span className="ml-auto">
              <Badge tone="malicious" icon="warning">
                {flagged} attacker{flagged > 1 ? "s" : ""}
              </Badge>
            </span>
          ) : null}
        </header>
        <div
          className="relative h-[52vh] min-h-[300px] lg:h-auto lg:min-h-0 lg:flex-1"
          data-testid="graph-scene"
          data-render-mode={mode ?? "pending"}
          role="img"
          aria-label={`Network graph: ${nodes.map(graphCaption).join("; ") || "waiting for traffic"}. The list beside it has the same nodes.`}
        >
          {mode === "3d" ? (
            <Graph3D
              data={data}
              rateVersion={rateVersion}
              reduced={reduced}
              selected={selected}
              onSelect={setSelected}
            />
          ) : mode === "2d" ? (
            <Graph2D data={data} selected={selected} onSelect={setSelected} />
          ) : null}
          {mode ? (
            <p className="pointer-events-none absolute bottom-2 left-3 text-[11px] text-ink-subtle">
              {mode === "3d"
                ? "3D · drag to orbit, scroll to zoom, click a node"
                : `2D view · ${render?.reason ?? ""}`}
            </p>
          ) : null}
        </div>
      </section>

      <aside className="glass flex min-h-0 flex-col overflow-hidden" aria-labelledby="nodes-title">
        <h2
          id="nodes-title"
          className="border-b border-line p-3 font-display text-lg font-semibold"
        >
          Nodes
        </h2>
        <ul className="max-h-72 overflow-y-auto p-2 lg:max-h-[45%]" data-testid="graph-nodes">
          {nodes.map((n) => (
            <li key={n.id}>
              <button
                type="button"
                onClick={() => setSelected(n.id === selected ? null : n.id)}
                aria-pressed={n.id === selected}
                data-flagged={n.flagged ? "true" : "false"}
                data-role={n.role}
                className={`flex w-full items-center gap-2 rounded-control px-2.5 py-2 text-left text-sm ${
                  n.id === selected ? "bg-normal/10 ring-1 ring-normal/60" : "hover:bg-glass"
                } ${n.flagged ? "text-malicious" : ""}`}
              >
                <Icon
                  name={
                    n.flagged
                      ? "warning"
                      : n.role === "gcs"
                        ? "plug"
                        : n.role === "drone"
                          ? "airspace"
                          : "dot"
                  }
                  width={16}
                  height={16}
                  className="shrink-0"
                />
                <span className="flex-1 truncate">{graphCaption(n).replace(/^⚠ /, "")}</span>
                <span className="tabular font-mono text-xs text-ink-subtle">
                  {Math.round(n.rate)}/s
                </span>
              </button>
            </li>
          ))}
          {nodes.length === 0 ? (
            <li className="p-3 text-sm text-ink-muted">
              <span role="status">Waiting for traffic…</span>
            </li>
          ) : null}
        </ul>
        <div
          className="min-h-0 flex-1 overflow-y-auto border-t border-line p-4"
          data-testid="node-detail"
        >
          {node ? (
            <div className="flex flex-col gap-3 text-sm">
              <div>
                <h3 className="font-display text-base font-semibold">{graphCaption(node)}</h3>
                <p className="text-ink-muted">{roleLabel(node)}</p>
              </div>
              {node.flagged ? (
                <p className="text-malicious">
                  <Icon name="warning" width={16} height={16} className="mr-1 inline" />
                  Flagged for {attackList(node)}.{" "}
                  <Link
                    href={`/alerts${node.droneId ? `?drone=${node.droneId}` : ""}`}
                    className="underline underline-offset-4"
                  >
                    See the alerts
                  </Link>
                </p>
              ) : null}
              <div>
                <h4 className="text-xs font-medium uppercase tracking-wide text-ink-subtle">
                  Links
                </h4>
                <ul className="mt-1 flex flex-col gap-1">
                  {links.map((l) => {
                    const other = data.nodes.find(
                      (x) => x.id === (l.from === node.id ? l.to : l.from),
                    );
                    return (
                      <li key={l.id} className="flex justify-between gap-2">
                        <span className={l.flagged ? "text-malicious" : ""}>
                          {other ? graphCaption(other) : l.id}
                        </span>
                        <span className="tabular font-mono text-xs text-ink-subtle">
                          {Math.round(l.rate)} msg/s
                        </span>
                      </li>
                    );
                  })}
                </ul>
              </div>
              <div>
                <h4 className="text-xs font-medium uppercase tracking-wide text-ink-subtle">
                  Latest messages
                </h4>
                <ul className="mt-1 flex flex-col gap-0.5 font-mono text-[12px] text-ink-muted">
                  {recent.map((m) => (
                    <li key={m.id} className="truncate">
                      {m.msg.msg_type} · {m.msg.src_ip}:{m.msg.src_port}/{m.msg.sys_id}
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          ) : (
            <p className="text-sm text-ink-muted">
              Select a node to see its links and latest messages.
            </p>
          )}
        </div>
      </aside>
    </div>
  );
}
