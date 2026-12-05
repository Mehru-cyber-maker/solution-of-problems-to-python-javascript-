"use client";

import dynamic from "next/dynamic";
import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent } from "react";

import { snapshotClassifier } from "@/lib/airspace/flags";
import type { AirNode } from "@/lib/airspace/model";
import { PARTICLE_SHAPE, samplingLabel, type SamplingInfo } from "@/lib/airspace/particles";
import { useFeedInfo, useFeedSubscription, useLive, useLiveStore } from "@/lib/data/LiveProvider";
import type { MessageEnvelope } from "@/lib/data/types";
import { useReducedMotion } from "@/lib/hooks/useReducedMotion";
import { useRenderMode } from "@/lib/hooks/useRenderMode";
import { resetTimings, timingSummary, type TimingSummary } from "@/lib/perf";
import { publicConfig } from "@/lib/publicConfig";

import { Badge } from "../ui/Badge";
import { Icon } from "../ui/Icon";
import { Airspace2D } from "./Airspace2D";
import type { ResettableControls } from "./AirspaceCanvas";
import { useAirspaceEngine } from "./engine";
import { nodeCaption } from "./labels";
import { MessageFeed } from "./MessageFeed";
import { PacketInspector } from "./PacketInspector";

// three.js loads only where 3D is used.
const AirspaceCanvas = dynamic(() => import("./AirspaceCanvas"), { ssr: false });

const NO_FLAGS = { senders: [], evidence: [] };
const CLICK_SLOP_PX = 6;

declare global {
  interface Window {
    /** Mock mode only: drawn particles' screen positions and main-thread timings, for the e2e tests. */
    __airspace?: {
      points(max?: number): { x: number; y: number; id: string; malicious: boolean }[];
      timings(): Record<string, TimingSummary | null>;
      resetTimings(): void;
    };
  }
}

function Glyph({ shape }: { shape: "circle" | "triangle" }) {
  return (
    <svg viewBox="0 0 12 12" width={12} height={12} aria-hidden="true">
      {shape === "circle" ? (
        <circle cx="6" cy="6" r="4" className="fill-normal" />
      ) : (
        <path d="M6 1.5l4.8 8.5H1.2z" className="fill-malicious" />
      )}
    </svg>
  );
}

function NodeList({ nodes }: { nodes: AirNode[] }) {
  return (
    <ul
      aria-label="Nodes in the scene"
      className="flex flex-wrap gap-2 border-t border-line p-3 text-xs"
      data-testid="node-list"
    >
      {nodes.map((n) => (
        <li
          key={n.key}
          data-role={n.role}
          data-flagged={n.flagged ? "true" : "false"}
          className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 ${
            n.flagged ? "border-malicious/50 text-malicious" : "border-line text-ink-muted"
          }`}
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
            width={14}
            height={14}
          />
          {nodeCaption(n)}
        </li>
      ))}
    </ul>
  );
}

/**
 * The airspace scene with its feed. Used live (`/airspace`) and by the forensics replay, which passes its own
 * title and drives pause from its replay controls (`paused`).
 */
export function AirspaceView({
  title = "Live airspace",
  paused: controlledPaused,
  className = "lg:h-[calc(100dvh-7.5rem)]",
}: {
  title?: string;
  /** When set, the caller controls pause (the internal button is hidden). */
  paused?: boolean;
  className?: string;
} = {}) {
  const store = useLiveStore();
  const subscribe = useFeedSubscription();
  const { load, inWorker } = useFeedInfo();
  const engine = useAirspaceEngine(store, subscribe, publicConfig.maxParticles);
  const render = useRenderMode();
  const reduced = useReducedMotion();
  const airspace = useLive((s) => s.airspace);
  const messages = useLive((s) => s.messages);
  const mock = publicConfig.dataSource === "mock";

  const [paused, setPaused] = useState(false);
  const [frozen, setFrozen] = useState<MessageEnvelope[] | null>(null);
  const [selected, setSelected] = useState<MessageEnvelope | null>(null);
  const [ready, setReady] = useState(false);
  const [info, setInfo] = useState<SamplingInfo | null>(null);
  const controls = useRef<ResettableControls | null>(null);
  const down = useRef<{ x: number; y: number } | null>(null);

  const flags = airspace?.flags ?? null;
  const isBad = useMemo(() => {
    const c = snapshotClassifier(flags ?? NO_FLAGS);
    return (env: MessageEnvelope) => c(env.id, env.msg);
  }, [flags]);
  const nodes = useMemo(() => airspace?.nodes ?? [], [airspace]);
  const links = useMemo(() => airspace?.links ?? [], [airspace]);
  const drones = useMemo(
    () => nodes.flatMap((n) => (n.role === "drone" && n.droneId !== null ? [n.droneId] : [])),
    [nodes],
  );

  useEffect(() => {
    const h = setInterval(() => setInfo(engine.field.sampling(engine.clock.now())), 500);
    return () => clearInterval(h);
  }, [engine]);

  useEffect(() => {
    if (!mock) return;
    window.__airspace = {
      points(max = 50) {
        const out: { x: number; y: number; id: string; malicious: boolean }[] = [];
        for (const cls of ["malicious", "normal"] as const) {
          const count = cls === "malicious" ? engine.field.badCount : engine.field.normalCount;
          for (let i = 0; i < Math.min(count, max); i++) {
            const p = engine.project(cls, i);
            const env = engine.field.messageAt(cls, i);
            if (p && env) out.push({ ...p, id: env.id, malicious: cls === "malicious" });
          }
        }
        return out;
      },
      timings: () =>
        Object.fromEntries(
          ["feed-batch", "particle-step", "particle-upload"].map((k) => [k, timingSummary(k)]),
        ),
      resetTimings,
    };
    return () => {
      delete window.__airspace;
    };
  }, [engine, mock]);

  const controlled = controlledPaused !== undefined;
  useEffect(() => {
    if (!controlled) return;
    if (controlledPaused) engine.clock.pause();
    else engine.clock.resume();
  }, [controlled, controlledPaused, engine]);

  const togglePause = useCallback(() => {
    if (engine.clock.paused) {
      engine.clock.resume();
      setFrozen(null);
      setPaused(false);
    } else {
      engine.clock.pause();
      setFrozen(store.getState().messages);
      setPaused(true);
    }
  }, [engine, store]);

  const onPointerDown = (e: PointerEvent) => {
    down.current = { x: e.clientX, y: e.clientY };
  };
  const onPointerUp = (e: PointerEvent) => {
    const d = down.current;
    down.current = null;
    if (!d || Math.hypot(e.clientX - d.x, e.clientY - d.y) > CLICK_SLOP_PX) return; // a drag, not a click
    const env = engine.pick(e.clientX, e.clientY);
    if (env) setSelected(env);
  };

  const mode = render?.mode ?? null;
  const shown = frozen ?? messages;
  const live = info?.live ?? 0;
  const sampled = info ? Math.min(info.normal, info.malicious) < 0.999 : false;

  return (
    <div
      className={`mx-auto flex w-full max-w-[1440px] flex-col gap-4 lg:grid lg:grid-cols-[minmax(0,1fr)_24rem] ${className}`}
    >
      <section
        aria-labelledby="scene-title"
        className="glass relative flex min-h-0 flex-col overflow-hidden"
      >
        <header className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line p-3">
          <h2 id="scene-title" className="font-display text-lg font-semibold">
            {title}
          </h2>
          <ul className="flex items-center gap-3 text-xs text-ink-muted" aria-label="Legend">
            <li className="inline-flex items-center gap-1.5">
              <Glyph shape={PARTICLE_SHAPE.normal.glyph} /> Normal packet
            </li>
            <li className="inline-flex items-center gap-1.5">
              <Glyph shape={PARTICLE_SHAPE.malicious.glyph} /> Malicious packet
            </li>
          </ul>
          <p
            className="tabular text-xs text-ink-muted"
            data-testid="particle-stats"
            data-live={live}
            data-sampled={sampled ? "true" : "false"}
          >
            {reduced
              ? "Reduced motion: link rates instead of particles"
              : `${live.toLocaleString("en-GB")} / ${engine.field.capacity.toLocaleString("en-GB")} particles · ${
                  info ? `drawing ${samplingLabel(info.normal)}` : "starting"
                }${info && info.malicious < 0.999 ? ` (malicious ${samplingLabel(info.malicious)})` : ""}`}
          </p>
          {load > 0 ? (
            <Badge tone="warning" icon="layers">
              Synthetic load +{load.toLocaleString("en-GB")} msg/s
            </Badge>
          ) : null}
          <div className="ml-auto flex items-center gap-2">
            {mode === "3d" ? (
              <button type="button" className="btn" onClick={() => controls.current?.reset()}>
                <Icon name="reset" width={16} height={16} /> Reset view
              </button>
            ) : null}
            {controlled ? null : (
              <button
                type="button"
                className="btn"
                aria-pressed={paused}
                onClick={togglePause}
                data-testid="pause"
              >
                <Icon name={paused ? "play" : "pause"} width={16} height={16} />
                {paused ? "Resume" : "Pause"}
              </button>
            )}
          </div>
        </header>

        <div
          className="relative h-[52vh] min-h-[300px] lg:h-auto lg:min-h-0 lg:flex-1"
          onPointerDown={onPointerDown}
          onPointerUp={onPointerUp}
          data-testid="airspace-scene"
          data-render-mode={mode ?? "pending"}
          data-ready={ready || mode === "2d" ? "true" : "false"}
          role="img"
          aria-label={`Airspace: ${nodes.map(nodeCaption).join("; ") || "waiting for traffic"}. Click a packet to inspect it, or use the message feed.`}
        >
          {mode === "3d" ? (
            <AirspaceCanvas
              engine={engine}
              nodes={nodes}
              links={links}
              reduced={reduced}
              controlsRef={controls}
              onReady={() => setReady(true)}
            />
          ) : mode === "2d" ? (
            <Airspace2D engine={engine} reduced={reduced} />
          ) : null}
          {mode ? (
            <p className="pointer-events-none absolute bottom-2 left-3 text-[11px] text-ink-subtle">
              {mode === "3d"
                ? "3D · drag to orbit, scroll to zoom"
                : `2D view · ${render?.reason ?? ""}`}
              {inWorker ? " · parsed in a Web Worker" : ""}
            </p>
          ) : null}
        </div>
        {selected ? (
          <div className="absolute inset-x-3 bottom-3 top-16 z-20 flex justify-end lg:left-auto lg:w-[22rem]">
            <div className="flex w-full flex-col">
              <PacketInspector
                message={selected}
                flags={flags}
                mock={mock}
                onClose={() => setSelected(null)}
              />
            </div>
          </div>
        ) : null}
        <NodeList nodes={nodes} />
      </section>

      <MessageFeed
        messages={shown}
        isBad={isBad}
        drones={drones}
        paused={controlled ? controlledPaused : paused}
        onSelect={setSelected}
        selectedId={selected?.id ?? null}
      />
    </div>
  );
}
