"use client";

import { useEffect, useRef } from "react";

import { signal, surface } from "@/design/tokens";
import { recordTiming } from "@/lib/perf";

import type { AirspaceEngine } from "./engine";
import { sceneCaption } from "./labels";

const LINK = "#4f6b93";
const MUTED = "#a9b6cb";

/**
 * The 2D fallback (FR-57): a top-down view of the same scene on a Canvas 2D, fed by the same engine. Normal
 * packets are circles, malicious packets triangles. With reduced motion nothing moves: links show their rates.
 */
export function Airspace2D({ engine, reduced }: { engine: AirspaceEngine; reduced: boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const view = useRef({ cx: 0, cy: 0, k: 1, dpr: 1, w: 0, h: 0 });

  useEffect(() => {
    const el = canvas.current;
    const ctx = el?.getContext("2d");
    if (!el || !ctx) return;
    const p = new Float32Array(3);
    let raf = 0;
    let last = performance.now();

    const fit = () => {
      const r = el.getBoundingClientRect();
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      el.width = Math.max(1, Math.round(r.width * dpr));
      el.height = Math.max(1, Math.round(r.height * dpr));
      view.current = { cx: r.width / 2, cy: r.height / 2, k: 1, dpr, w: r.width, h: r.height };
      rescale();
    };

    /** Fits every node in view (labels need room on the right, hence the margin). */
    const rescale = () => {
      let reach = 4;
      for (const n of engine.driver.nodes)
        reach = Math.max(reach, Math.abs(n.pos[0]), Math.abs(n.pos[2]));
      const { w, h } = view.current;
      view.current.k = Math.max(1, (Math.min(w, h) / 2 - 28) / (reach * 1.08));
    };

    const sx = (x: number) => view.current.cx + x * view.current.k;
    const sy = (z: number) => view.current.cy + z * view.current.k;

    engine.setProjector((cls, index) => {
      const pos = cls === "malicious" ? engine.field.badPos : engine.field.normalPos;
      const r = el.getBoundingClientRect();
      return { x: r.left + sx(pos[index * 3] ?? 0), y: r.top + sy(pos[index * 3 + 2] ?? 0) };
    });

    const draw = () => {
      rescale();
      const { dpr, w, h } = view.current;
      const { driver, field } = engine;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = surface.sunken;
      ctx.fillRect(0, 0, w, h);

      // Range rings, so distances read at a glance.
      ctx.strokeStyle = "rgba(160,190,240,0.08)";
      ctx.lineWidth = 1;
      for (const r of [2, 4, 6, 8]) {
        ctx.beginPath();
        ctx.arc(sx(0), sy(0), r * view.current.k, 0, Math.PI * 2);
        ctx.stroke();
      }

      driver.links.forEach((l, i) => {
        ctx.strokeStyle = l.flagged ? signal.malicious : LINK;
        ctx.globalAlpha = 0.7;
        ctx.setLineDash(l.flagged ? [6, 4] : []);
        ctx.beginPath();
        for (let s = 0; s <= 16; s++) {
          driver.curve(i, s / 16, p, 0);
          if (s === 0) ctx.moveTo(sx(p[0] ?? 0), sy(p[2] ?? 0));
          else ctx.lineTo(sx(p[0] ?? 0), sy(p[2] ?? 0));
        }
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.globalAlpha = 1;
        if (reduced) {
          driver.curve(i, 0.5, p, 0);
          ctx.font = "11px ui-monospace, monospace";
          ctx.fillStyle = l.flagged ? signal.malicious : MUTED;
          ctx.fillText(
            `${l.flagged ? "⚠ " : ""}${Math.round(l.rate)}/s`,
            sx(p[0] ?? 0) + 4,
            sy(p[2] ?? 0) - 4,
          );
        }
      });

      if (!reduced) {
        ctx.fillStyle = signal.normal;
        for (let i = 0; i < field.normalCount; i++) {
          ctx.beginPath();
          ctx.arc(
            sx(field.normalPos[i * 3] ?? 0),
            sy(field.normalPos[i * 3 + 2] ?? 0),
            2.2,
            0,
            Math.PI * 2,
          );
          ctx.fill();
        }
        ctx.fillStyle = signal.malicious;
        for (let i = 0; i < field.badCount; i++) {
          const x = sx(field.badPos[i * 3] ?? 0);
          const y = sy(field.badPos[i * 3 + 2] ?? 0);
          ctx.beginPath();
          ctx.moveTo(x, y - 5);
          ctx.lineTo(x + 4.5, y + 3.5);
          ctx.lineTo(x - 4.5, y + 3.5);
          ctx.closePath();
          ctx.fill();
        }
      }

      ctx.font = "12px Inter, system-ui, sans-serif";
      driver.nodes.forEach((n, i) => {
        driver.nodePosition(i, p);
        const x = sx(p[0] ?? 0);
        const y = sy(p[2] ?? 0);
        ctx.lineWidth = 1.5;
        if (n.role === "gcs") {
          ctx.fillStyle = "#334766";
          ctx.strokeStyle = signal.normal;
          ctx.fillRect(x - 8, y - 8, 16, 16);
          ctx.strokeRect(x - 8, y - 8, 16, 16);
        } else if (n.role === "drone") {
          ctx.fillStyle = "#c9d6ea";
          ctx.beginPath();
          ctx.arc(x, y, 7, 0, Math.PI * 2);
          ctx.fill();
          ctx.strokeStyle = signal.normal;
          ctx.stroke();
        } else {
          ctx.strokeStyle = n.flagged ? signal.malicious : "#6b7a93";
          ctx.fillStyle = n.flagged ? signal.malicious : "transparent";
          ctx.beginPath();
          ctx.moveTo(x, y - 9);
          ctx.lineTo(x + 8, y + 6);
          ctx.lineTo(x - 8, y + 6);
          ctx.closePath();
          if (n.flagged) ctx.fill();
          ctx.stroke();
        }
        ctx.fillStyle = n.flagged ? signal.malicious : MUTED;
        ctx.fillText(`${n.flagged ? "⚠ " : ""}${sceneCaption(n)}`, x + 12, y + 4);
      });
    };

    const frame = (now: number) => {
      const t0 = performance.now();
      engine.driver.tick(now - last, reduced);
      last = now;
      if (!reduced) engine.field.step(engine.clock.now(), engine.driver.curve);
      recordTiming("particle-step", performance.now() - t0);
      draw();
      raf = requestAnimationFrame(frame);
    };

    fit();
    const ro = new ResizeObserver(() => {
      fit();
      if (reduced) draw();
    });
    ro.observe(el);
    // Reduced motion: a still picture, redrawn twice a second as positions and rates change.
    let timer: ReturnType<typeof setInterval> | undefined;
    const still = () => {
      engine.driver.tick(0, true);
      draw();
    };
    if (reduced) {
      still();
      timer = setInterval(still, 500);
    } else raf = requestAnimationFrame(frame);
    return () => {
      cancelAnimationFrame(raf);
      if (timer) clearInterval(timer);
      ro.disconnect();
      engine.setProjector(null);
    };
  }, [engine, reduced]);

  return (
    <canvas
      ref={canvas}
      className="block h-full w-full"
      aria-hidden="true"
      data-testid="airspace-2d"
    />
  );
}
