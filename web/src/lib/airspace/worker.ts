/**
 * The Web Worker that owns the data source (ADR-0012, decision 2): it opens `/ws/live` (or replays the mock
 * flight), parses and validates every frame, runs the airspace model and posts one batch per 100 ms.
 *
 * The access token lives in the page's memory (ADR-0011); the page hands the current token to the worker
 * and refreshes it when the worker asks. The worker never stores it anywhere else.
 */
import { createLiveSource } from "@/lib/data/live";
import { withSyntheticLoad } from "@/lib/data/mock/load";
import { MockControl } from "@/lib/data/mock/overlay";
import { createMockSource, fetchFlight } from "@/lib/data/mock/source";

import { createPipelineFeed } from "./feed";
import type { FromWorker, ToWorker } from "./protocol";

interface WorkerScope {
  postMessage(message: FromWorker, transfer?: Transferable[]): void;
  onmessage: ((ev: MessageEvent<ToWorker>) => void) | null;
}

const scope = self as unknown as WorkerScope;
let stop: (() => void) | null = null;
let token: string | null = null;
let pendingRefresh: ((ok: boolean) => void) | null = null;
/** Blocks, status overrides and injected records from the page's mock backend (mock mode only). */
let control = new MockControl();

scope.onmessage = (ev) => {
  const msg = ev.data;
  switch (msg.type) {
    case "start": {
      stop?.();
      token = msg.token;
      control = new MockControl();
      const source =
        msg.dataSource === "live"
          ? createLiveSource({
              url: msg.wsUrl,
              getAccessToken: () => token,
              refresh: () =>
                new Promise<boolean>((resolve) => {
                  pendingRefresh = resolve;
                  scope.postMessage({ type: "refresh" });
                }),
            })
          : withSyntheticLoad(
              createMockSource({
                loadFlight: () => fetchFlight(msg.flightUrl),
                epochMs: msg.epochMs,
                fromMs: msg.fromMs,
                control,
              }),
              msg.load,
            );
      stop = createPipelineFeed(source).start({
        onBatch: (batch) =>
          scope.postMessage({ type: "batch", batch }, [
            batch.route.link.buffer,
            batch.route.bits.buffer,
          ]),
        onState: (state) => scope.postMessage({ type: "state", state }),
      });
      break;
    }
    case "token":
      token = msg.token;
      break;
    case "refreshed":
      token = msg.token;
      pendingRefresh?.(msg.ok);
      pendingRefresh = null;
      break;
    case "mock-overlay":
      control.setOverlay(msg.overlay);
      break;
    case "mock-inject":
      control.inject(msg.injection);
      break;
    case "stop":
      stop?.();
      stop = null;
      break;
  }
};
