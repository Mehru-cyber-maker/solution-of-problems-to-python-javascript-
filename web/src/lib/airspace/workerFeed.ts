/** The page side of the feed worker: starts it, relays the token and turns its messages into feed batches. */
import type { MockLink } from "@/lib/data/mock/overlay";

import type { Feed } from "./feed";
import type { FromWorker, ToWorker } from "./protocol";

export interface WorkerLike {
  postMessage(message: ToWorker): void;
  onmessage: ((ev: MessageEvent<FromWorker>) => void) | null;
  onerror: ((ev: ErrorEvent) => void) | null;
  terminate(): void;
}

export interface WorkerFeedOptions {
  dataSource: "mock" | "live";
  wsUrl: string;
  flightUrl: string;
  load: number;
  /** Mock only: the shared timeline's start and where the live feed starts reading (ADR-0013). */
  epochMs?: number;
  fromMs?: number;
  getAccessToken: () => string | null;
  refresh: () => Promise<boolean>;
  /** Called when the worker cannot run (script failed to load): the caller falls back to the main thread. */
  onWorkerError?: () => void;
  createWorker?: () => WorkerLike;
}

export const defaultCreateWorker = (): WorkerLike =>
  new Worker(new URL("./worker.ts", import.meta.url), {
    type: "module",
    name: "sentinel-feed",
  }) as unknown as WorkerLike;

export function createWorkerFeed(options: WorkerFeedOptions): Feed & { mock: MockLink } {
  const create = options.createWorker ?? defaultCreateWorker;
  let current: WorkerLike | null = null;
  return {
    kind: options.dataSource,
    inWorker: true,
    mock: {
      setOverlay: (overlay) => current?.postMessage({ type: "mock-overlay", overlay }),
      inject: (injection) => current?.postMessage({ type: "mock-inject", injection }),
    },
    start({ onBatch, onState }) {
      const worker = create();
      current = worker;
      let stopped = false;
      worker.onmessage = (ev) => {
        if (stopped) return;
        const msg = ev.data;
        if (msg.type === "batch") onBatch(msg.batch);
        else if (msg.type === "state") onState(msg.state);
        else if (msg.type === "refresh") {
          void options.refresh().then((ok) => {
            if (!stopped)
              worker.postMessage({ type: "refreshed", ok, token: options.getAccessToken() });
          });
        }
      };
      worker.onerror = () => {
        if (stopped) return;
        stopped = true;
        current = null;
        worker.terminate();
        options.onWorkerError?.();
      };
      worker.postMessage({
        type: "start",
        dataSource: options.dataSource,
        wsUrl: options.wsUrl,
        flightUrl: options.flightUrl,
        token: options.getAccessToken(),
        load: options.dataSource === "mock" ? options.load : 0,
        epochMs: options.epochMs ?? Date.now(),
        fromMs: options.fromMs ?? options.epochMs ?? Date.now(),
      });
      return () => {
        if (!stopped) worker.postMessage({ type: "stop" });
        stopped = true;
        current = null;
        worker.terminate();
        onState("closed");
      };
    },
  };
}
