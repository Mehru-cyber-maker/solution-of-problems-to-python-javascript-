"use client";

import { useEffect, useRef, useState } from "react";

import { useClientValue } from "@/lib/hooks/useClient";
import { frameSummary, readRendererStats } from "@/lib/perf";

const WINDOW = 120;

/**
 * Development-only FPS / frame-time overlay (also with ?perf=1 in any build). Measures requestAnimationFrame
 * intervals, so it covers the 2D pages too; 3D canvases add draw calls and triangles through lib/perf.
 */
const isEnabled = () =>
  process.env.NODE_ENV === "development" ||
  new URLSearchParams(window.location.search).get("perf") === "1";

export function PerfOverlay() {
  const enabled = useClientValue(isEnabled, false);
  const [text, setText] = useState<string[]>([]);
  const frames = useRef<number[]>([]);

  useEffect(() => {
    if (!enabled) return;
    let last = performance.now();
    let raf = 0;
    let lastPaint = last;
    const loop = (t: number) => {
      frames.current.push(t - last);
      if (frames.current.length > WINDOW) frames.current.shift();
      last = t;
      if (t - lastPaint > 500) {
        lastPaint = t;
        const { fps, p95Ms } = frameSummary(frames.current);
        const r = readRendererStats();
        const mem = (performance as Performance & { memory?: { usedJSHeapSize: number } }).memory;
        setText([
          `${fps.toFixed(0)} fps · p95 ${p95Ms.toFixed(1)} ms`,
          r ? `${r.calls} draws · ${(r.triangles / 1000).toFixed(1)}k tris` : "no 3D canvas",
          mem ? `heap ${(mem.usedJSHeapSize / 1048576).toFixed(0)} MB` : "",
        ]);
      }
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [enabled]);

  if (!enabled) return null;
  return (
    <div
      data-testid="perf-overlay"
      aria-hidden="true"
      className="pointer-events-none fixed bottom-3 right-3 z-50 rounded-control border border-line bg-sunken/85 px-3 py-2 font-mono text-[12px] leading-5 text-ink-muted"
    >
      {text.filter(Boolean).map((l) => (
        <div key={l.slice(0, 8)}>{l}</div>
      ))}
    </div>
  );
}
