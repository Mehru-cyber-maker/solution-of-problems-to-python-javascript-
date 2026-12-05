/**
 * The feed: a data source (mock replay or `/ws/live`) plus the airspace model, delivered to the page in
 * batches at most every 100 ms (ADR-0012). In the browser it runs inside a Web Worker (worker.ts), so JSON
 * parsing, validation, routing and classification never block the render loop; where workers are
 * unavailable (tests, very old browsers) the same pipeline runs on the main thread.
 */
import type { ConnectionState, DataSource, WsFrame } from "@/lib/data/types";

import { AirspaceModel, type ModelSnapshot, type RouteBatch } from "./model";

export const FLUSH_MS = 100;

export interface FeedBatch {
  frames: WsFrame[];
  /** Route of every message of `frames`, in order (frame by frame). */
  route: RouteBatch;
  /** The airspace layout; null when it did not change since the previous batch. */
  model: ModelSnapshot | null;
}

export interface FeedHandlers {
  onBatch: (batch: FeedBatch) => void;
  onState: (state: ConnectionState) => void;
}

export interface Feed {
  readonly kind: "mock" | "live";
  readonly inWorker: boolean;
  start(handlers: FeedHandlers): () => void;
}

/** Collects frames between flushes; routes each frame's messages when it arrives. */
export class FeedPipeline {
  private frames: WsFrame[] = [];
  private links: Int32Array[] = [];
  private bits: Uint8Array[] = [];
  private first = true;
  readonly model = new AirspaceModel();

  push(frame: WsFrame, nowMs: number): void {
    const r = this.model.ingest(frame.messages, frame.alerts, nowMs);
    this.frames.push(frame);
    this.links.push(r.link);
    this.bits.push(r.bits);
  }

  /** The batch since the last flush, or null when there is nothing to send. */
  flush(nowMs: number): FeedBatch | null {
    const model = this.model.snapshot(nowMs, this.first);
    if (this.frames.length === 0 && model === null) return null;
    this.first = false;
    const n = this.links.reduce((s, a) => s + a.length, 0);
    const link = new Int32Array(n);
    const bits = new Uint8Array(n);
    let o = 0;
    this.links.forEach((a, i) => {
      link.set(a, o);
      bits.set(this.bits[i] ?? new Uint8Array(0), o);
      o += a.length;
    });
    const batch: FeedBatch = { frames: this.frames, route: { link, bits }, model };
    this.frames = [];
    this.links = [];
    this.bits = [];
    return batch;
  }
}

export interface InThreadOptions {
  now?: () => number;
  every?: (fn: () => void, ms: number) => () => void;
}

const browserEvery = (fn: () => void, ms: number) => {
  const h = globalThis.setInterval(fn, ms);
  return () => globalThis.clearInterval(h);
};

/** Runs `source` through the pipeline in the current thread (the worker uses this too). */
export function createPipelineFeed(source: DataSource, options: InThreadOptions = {}): Feed {
  const now = options.now ?? (() => Date.now());
  const every = options.every ?? browserEvery;
  return {
    kind: source.kind,
    inWorker: false,
    start({ onBatch, onState }) {
      const pipeline = new FeedPipeline();
      const stopSource = source.start({
        onFrame: (frame) => pipeline.push(frame, now()),
        onState,
      });
      const stopTimer = every(() => {
        const batch = pipeline.flush(now());
        if (batch) onBatch(batch);
      }, FLUSH_MS);
      return () => {
        stopTimer();
        stopSource();
      };
    },
  };
}
