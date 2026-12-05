"use client";

import { useGSAP } from "@gsap/react";
import gsap from "gsap";
import { ScrollTrigger } from "gsap/ScrollTrigger";
import dynamic from "next/dynamic";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { useMediaQuery } from "@/lib/hooks/useMediaQuery";
import { useReducedMotion } from "@/lib/hooks/useReducedMotion";
import { useRenderMode } from "@/lib/hooks/useRenderMode";

import type { StageSignal } from "./DroneCanvas";
import { DronePoster } from "./DronePoster";
import { activeLayerAt, LAYERS, poseAt } from "./layers";
import { Marker } from "./Marker";

gsap.registerPlugin(ScrollTrigger, useGSAP);

// three.js and the scene load only on devices that get 3D, after the page is idle (the text paints first).
const DroneCanvas = dynamic(() => import("./DroneCanvas"), { ssr: false });

function whenIdle(fn: () => void): () => void {
  if ("requestIdleCallback" in window) {
    const h = window.requestIdleCallback(fn, { timeout: 1500 });
    return () => window.cancelIdleCallback(h);
  }
  const h = setTimeout(fn, 300);
  return () => clearTimeout(h);
}

/**
 * The landing page's first screen and scroll story: the drone turns and comes apart into the five services
 * while the list beside it names each one. Pinned only on wide screens with motion allowed; otherwise the
 * exploded drone and the full list are shown as they are.
 */
export function DroneStage({ intro }: { intro: ReactNode }) {
  const reduced = useReducedMotion();
  const wide = useMediaQuery("(min-width: 1024px)");
  const render = useRenderMode();
  const pin = wide && !reduced;

  const track = useRef<HTMLElement>(null);
  const stage = useRef<HTMLDivElement>(null);
  const signal = useRef<StageSignal>({ progress: 1 });
  const [active, setActive] = useState(-1);
  const [load3d, setLoad3d] = useState(false);
  const [ready3d, setReady3d] = useState(false);
  const [visible, setVisible] = useState(true);

  useGSAP(
    () => {
      const el = stage.current;
      if (!pin) {
        signal.current.progress = 1;
        el?.style.setProperty("--explode", "1");
        return;
      }
      const apply = (p: number) => {
        signal.current.progress = p;
        el?.style.setProperty("--explode", poseAt(p).explode.toFixed(3));
        setActive(activeLayerAt(p));
      };
      apply(0);
      ScrollTrigger.create({
        trigger: track.current,
        start: "top top",
        end: "bottom bottom",
        onUpdate: (self) => apply(self.progress),
      });
    },
    { dependencies: [pin], scope: track, revertOnUpdate: true },
  );

  useEffect(() => {
    if (render?.mode !== "3d") return;
    return whenIdle(() => setLoad3d(true));
  }, [render?.mode]);

  useEffect(() => {
    const el = stage.current;
    if (!el) return;
    const io = new IntersectionObserver(([entry]) => setVisible(entry?.isIntersecting ?? true));
    io.observe(el);
    return () => io.disconnect();
  }, []);

  const onReady = useCallback(() => setReady3d(true), []);
  const shownActive = pin ? active : -1;

  return (
    <section
      ref={track}
      aria-labelledby="hero-title"
      className={pin ? "relative h-[320vh]" : "relative"}
    >
      <div className={pin ? "sticky top-0 h-dvh" : ""}>
        <div className="mx-auto grid h-full max-w-[1240px] content-center gap-6 px-gutter pb-10 pt-24 lg:grid-cols-[minmax(0,0.92fr)_minmax(0,1.08fr)] lg:grid-rows-[auto_auto] lg:gap-x-10 lg:gap-y-6 lg:pb-6 lg:pt-20">
          {/* Phone order: title, drone, list. Wide screens: title and list on the left, drone on the right. */}
          <div className="lg:self-end">{intro}</div>
          <div
            ref={stage}
            data-testid="drone-stage"
            data-render={render?.mode ?? "pending"}
            data-ready={ready3d ? "true" : "false"}
            title={
              render ? `Rendering: ${render.mode.toUpperCase()} (${render.reason})` : undefined
            }
            className="relative mx-auto aspect-square w-full max-w-[420px] lg:col-start-2 lg:row-span-2 lg:row-start-1 lg:max-w-none lg:self-center"
            style={{ ["--explode" as string]: pin ? "0" : "1" }}
          >
            <div
              className={`absolute inset-0 transition-opacity duration-500 ${ready3d ? "opacity-0" : "opacity-100"}`}
            >
              <DronePoster />
            </div>
            {load3d ? (
              <div className="absolute inset-0">
                <DroneCanvas signal={signal} reduced={reduced} active={visible} onReady={onReady} />
              </div>
            ) : null}
          </div>
          <ol
            className="flex flex-col gap-1.5 lg:self-start"
            aria-label="The five services, top to bottom"
          >
            {[...LAYERS].reverse().map((layer) => {
              const i = LAYERS.indexOf(layer);
              const on = shownActive === i;
              const open = !pin || on;
              return (
                <li
                  key={layer.node}
                  aria-current={on ? "step" : undefined}
                  className={`rounded-control border px-3 py-2 transition-colors ${
                    on ? "border-line bg-glass-strong" : "border-transparent"
                  }`}
                >
                  <div className="flex items-center gap-2.5">
                    <Marker service={layer.service} />
                    <span className="font-medium">{layer.name}</span>
                    <span className="font-mono text-xs text-ink-subtle">{layer.folder}</span>
                    <span className="ml-auto hidden text-xs text-ink-subtle sm:inline">
                      {layer.part}
                    </span>
                  </div>
                  {open ? <p className="mt-1 pl-6 text-sm text-ink-muted">{layer.text}</p> : null}
                </li>
              );
            })}
          </ol>
        </div>
      </div>
    </section>
  );
}
