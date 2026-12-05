/** Messages between the page and the feed worker (worker.ts). */
import type { MockInjection, MockOverlay } from "@/lib/data/mock/overlay";
import type { ConnectionState } from "@/lib/data/types";

import type { FeedBatch } from "./feed";

export type ToWorker =
  | {
      type: "start";
      dataSource: "mock" | "live";
      wsUrl: string;
      /** Absolute URL of the mock flight (workers resolve relative URLs against the script). */
      flightUrl: string;
      token: string | null;
      /** Synthetic extra msg/s, mock only (`?load=`). */
      load: number;
      /** Mock only: start of the shared timeline and where the live feed starts reading (ADR-0013). */
      epochMs: number;
      fromMs: number;
    }
  | { type: "mock-overlay"; overlay: MockOverlay }
  | { type: "mock-inject"; injection: MockInjection }
  | { type: "token"; token: string | null }
  | { type: "refreshed"; ok: boolean; token: string | null }
  | { type: "stop" };

export type FromWorker =
  | { type: "batch"; batch: FeedBatch }
  | { type: "state"; state: ConnectionState }
  | { type: "refresh" };
