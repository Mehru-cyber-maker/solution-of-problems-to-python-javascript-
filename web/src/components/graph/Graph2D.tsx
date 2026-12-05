"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { layout2d, type GraphData } from "@/lib/graph/graph";

import { graphCaption } from "./labels";

/**
 * The 2D fallback (weak GPU, low-end mobile, or `?render=2d`): an SVG with a fixed layout by role. Flagged
 * senders are red triangles with a ⚠ caption and dashed red links; everyone else is a circle (GCS a square).
 */
export function Graph2D({
  data,
  selected,
  onSelect,
}: {
  data: GraphData;
  selected: string | null;
  onSelect: (id: string | null) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 800, h: 420 });
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => {
      if (e)
        setSize({
          w: Math.max(320, Math.floor(e.contentRect.width)),
          h: Math.max(260, Math.floor(e.contentRect.height)),
        });
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const pos = useMemo(() => layout2d(data.nodes, size.w, size.h), [data.nodes, size]);

  return (
    <div ref={box} className="absolute inset-0" data-testid="graph-2d">
      <svg
        width={size.w}
        height={size.h}
        viewBox={`0 0 ${size.w} ${size.h}`}
        aria-hidden="true"
        onClick={() => onSelect(null)}
      >
        {data.links.map((l) => {
          const a = pos.get(l.from);
          const b = pos.get(l.to);
          if (!a || !b) return null;
          return (
            <g key={l.id}>
              <line
                x1={a.x}
                y1={a.y}
                x2={b.x}
                y2={b.y}
                stroke={l.flagged ? "var(--color-malicious)" : "rgba(148,175,230,0.5)"}
                strokeWidth={Math.min(6, 1 + Math.sqrt(l.rate) / 2)}
                strokeDasharray={l.flagged ? "6 4" : undefined}
              />
              <text
                x={(a.x + b.x) / 2}
                y={(a.y + b.y) / 2 - 6}
                textAnchor="middle"
                className="fill-ink-subtle text-[11px]"
              >
                {Math.round(l.rate)}/s
              </text>
            </g>
          );
        })}
        {data.nodes.map((n) => {
          const p = pos.get(n.id);
          if (!p) return null;
          const fill = n.flagged
            ? "var(--color-malicious)"
            : n.role === "sender"
              ? "var(--color-ink-subtle)"
              : "var(--color-normal)";
          const ring = n.id === selected ? "var(--color-focus)" : "transparent";
          return (
            <g
              key={n.id}
              transform={`translate(${p.x} ${p.y})`}
              onClick={(e) => {
                e.stopPropagation();
                onSelect(n.id);
              }}
              className="cursor-pointer"
              data-node={n.id}
            >
              {n.flagged ? (
                <path d="M0 -14 L13 9 L-13 9 Z" fill={fill} stroke={ring} strokeWidth={3} />
              ) : n.role === "gcs" ? (
                <rect
                  x={-11}
                  y={-11}
                  width={22}
                  height={22}
                  rx={3}
                  fill={fill}
                  stroke={ring}
                  strokeWidth={3}
                />
              ) : (
                <circle r={10} fill={fill} stroke={ring} strokeWidth={3} />
              )}
              <text
                y={26}
                textAnchor="middle"
                className={`text-[12px] font-medium ${n.flagged ? "fill-malicious" : "fill-ink"}`}
              >
                {graphCaption(n)}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
