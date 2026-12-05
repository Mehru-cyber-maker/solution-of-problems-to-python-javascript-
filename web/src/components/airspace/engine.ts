"use client";

import { useEffect, useState } from "react";

import { FLUSH_MS, type FeedBatch } from "@/lib/airspace/feed";
import { snapshotClassifier } from "@/lib/airspace/flags";
import type { ModelSnapshot } from "@/lib/airspace/model";
import { ParticleField, type ParticleClass } from "@/lib/airspace/particles";
import { SceneDriver } from "@/lib/airspace/scene";
import type { LiveStore } from "@/lib/data/store";
import type { MessageEnvelope } from "@/lib/data/types";

/** Scene time that stops while paused, so particles freeze in place and resume where they were. */
export class SceneClock {
  private pausedAt: number | null = null;
  private offset = 0;
  constructor(private readonly real: () => number = () => performance.now()) {}
  now(): number {
    return (this.pausedAt ?? this.real()) - this.offset;
  }
  get paused(): boolean {
    return this.pausedAt !== null;
  }
  pause(): void {
    this.pausedAt ??= this.real();
  }
  resume(): void {
    if (this.pausedAt === null) return;
    this.offset += this.real() - this.pausedAt;
    this.pausedAt = null;
  }
}

/** Screen position of a drawn particle (client pixels), set by whichever renderer is active. */
export type Projector = (cls: ParticleClass, index: number) => { x: number; y: number } | null;

/** Everything the renderers share; mutable on purpose (it is driven by the frame loop, not by React). */
export interface AirspaceEngine {
  field: ParticleField;
  driver: SceneDriver;
  clock: SceneClock;
  /** The active renderer's projection (null while none is mounted). */
  project: Projector;
  setProjector(p: Projector | null): void;
  /** Picks the drawn particle nearest to a client point, within `radius` pixels. */
  pick(x: number, y: number, radius?: number): MessageEnvelope | null;
}

export function createEngine(capacity: number): AirspaceEngine {
  const field = new ParticleField(capacity);
  let projector: Projector | null = null;
  const project: Projector = (cls, index) => (projector ? projector(cls, index) : null);
  return {
    field,
    driver: new SceneDriver(),
    clock: new SceneClock(),
    project,
    setProjector(p) {
      projector = p;
    },
    pick(x, y, radius = 16) {
      if (!projector) return null;
      let best: MessageEnvelope | null = null;
      let bestD = radius * radius;
      for (const cls of ["malicious", "normal"] as const) {
        const count = cls === "malicious" ? field.badCount : field.normalCount;
        for (let i = 0; i < count; i++) {
          const p = project(cls, i);
          if (!p) continue;
          const d = (p.x - x) ** 2 + (p.y - y) ** 2;
          if (d < bestD) {
            bestD = d;
            best = field.messageAt(cls, i);
          }
        }
      }
      return best;
    },
  };
}

function applyModel(engine: AirspaceEngine, model: ModelSnapshot, lastFlags: { v: number }) {
  engine.driver.setModel(model);
  if (model.flags.version !== lastFlags.v) {
    lastFlags.v = model.flags.version;
    const isBad = snapshotClassifier(model.flags);
    engine.field.recolor((env) => isBad(env.id, env.msg));
  }
}

/**
 * The particle engine for the page: subscribes to feed batches (outside React state), spawns one particle per
 * message, spread over the 100 ms the batch covers, and retunes the sampling every batch.
 */
export function useAirspaceEngine(
  store: LiveStore,
  subscribe: (fn: (b: FeedBatch) => void) => () => void,
  capacity: number,
): AirspaceEngine {
  const [engine] = useState(() => createEngine(capacity));

  useEffect(() => {
    const lastFlags = { v: -1 };
    const current = store.getState().airspace;
    if (current) applyModel(engine, current, lastFlags);
    return subscribe((batch) => {
      if (batch.model) applyModel(engine, batch.model, lastFlags);
      if (engine.clock.paused) return;
      const now = engine.clock.now();
      engine.field.retune(now);
      let i = 0;
      const total = batch.route.link.length;
      for (const frame of batch.frames) {
        for (const env of frame.messages) {
          const link = batch.route.link[i] ?? -1;
          const bits = batch.route.bits[i] ?? 0;
          if (link >= 0)
            engine.field.spawn(env, link, bits, now + (i / Math.max(1, total)) * FLUSH_MS);
          i++;
        }
      }
    });
  }, [engine, store, subscribe]);

  return engine;
}
