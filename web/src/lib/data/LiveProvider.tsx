"use client";

import {
  createContext,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useStore } from "zustand";

import { createPipelineFeed, type Feed, type FeedBatch } from "@/lib/airspace/feed";
import { createHttpApi } from "@/lib/api/http";
import type { SentinelApi } from "@/lib/api/sentinel";
import { createWorkerFeed } from "@/lib/airspace/workerFeed";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useClientValue } from "@/lib/hooks/useClient";
import { recordTiming } from "@/lib/perf";
import { publicConfig } from "@/lib/publicConfig";

import { createLiveSource } from "./live";
import { offlineReason, type OfflineReason } from "./offline";
import { parseLoad, withSyntheticLoad } from "./mock/load";
import { MockControl, type MockInjection, type MockLink, type MockOverlay } from "./mock/overlay";
import { HISTORY_MS, MockServer } from "./mock/server";
import { createMockSource, fetchFlight } from "./mock/source";
import { createLiveStore, type LiveState, type LiveStore } from "./store";
import type { DataSource } from "./types";

type BatchListener = (batch: FeedBatch) => void;

const OFFLINE_PROBE_MS = 5_000;

interface LiveContextValue {
  store: LiveStore;
  /** Every feed batch, for consumers that must not go through React state (the particle engine). */
  subscribe: (fn: BatchListener) => () => void;
  inWorker: boolean;
  /** The backend the pages query: the in-browser mock (ADR-0013) or the REST API (live mode, ADR-0014). */
  api: SentinelApi;
  /** False while the backend cannot be reached (live mode); the shell shows the offline banner. */
  apiReachable: boolean;
}

/** Forwards the mock server's changes to whichever feed is running (worker, or main thread after a fallback). */
class MockRelay implements MockLink {
  target: MockLink | null = null;
  private overlay: MockOverlay | null = null;
  connect(target: MockLink | null) {
    this.target = target;
    if (target && this.overlay) target.setOverlay(this.overlay);
  }
  setOverlay(overlay: MockOverlay) {
    this.overlay = overlay;
    this.target?.setOverlay(overlay);
  }
  inject(injection: MockInjection) {
    this.target?.inject(injection);
  }
  reset() {
    this.overlay = null;
    this.target = null;
  }
}

/** The latest auth callbacks, for the REST client created once per provider. */
class AuthBridge {
  constructor(private auth: ReturnType<typeof useAuth>) {}
  set(auth: ReturnType<typeof useAuth>) {
    this.auth = auth;
  }
  token(): string | null {
    return this.auth.getAccessToken();
  }
  refresh(): Promise<boolean> {
    return this.auth.refresh();
  }
}

export const LiveContext = createContext<LiveContextValue | null>(null);

/**
 * Starts the feed for signed-in pages (ADR-0012): a Web Worker owns the data source, parses frames and runs
 * the airspace model, and posts one batch per 100 ms. Each batch is one store update, so React renders at
 * most ten times a second from it. Without Worker support (or with an injected source in tests) the same
 * pipeline runs on the main thread.
 */
export function LiveProvider({
  children,
  source: injected,
}: {
  children: ReactNode;
  source?: DataSource;
}) {
  const auth = useAuth();
  const [store] = useState(createLiveStore);
  const [listeners] = useState(() => new Set<BatchListener>());
  const [workerFailed, setWorkerFailed] = useState(false);
  const workerSupported = useClientValue(() => typeof Worker !== "undefined", false);
  const [mockServer] = useState(() =>
    publicConfig.dataSource === "mock" ? new MockServer(() => fetchFlight()) : null,
  );
  const [relay] = useState(() => new MockRelay());
  const [apiReachable, setApiReachable] = useState(true);
  // The REST client reads the token and refreshes through the latest auth context.
  const [authBridge] = useState(() => new AuthBridge(auth));
  useLayoutEffect(() => {
    authBridge.set(auth);
  });
  const [api] = useState<SentinelApi>(
    () =>
      mockServer ??
      createHttpApi({
        baseUrl: publicConfig.apiUrl,
        getAccessToken: () => authBridge.token(),
        refresh: () => authBridge.refresh(),
        onReachable: setApiReachable,
      }),
  );
  const inWorker = !injected && workerSupported && !workerFailed;
  const signedIn = auth.session !== null;

  // One timeline for the feed and the mock backend: it starts HISTORY_MS before sign-in, so the backend has a
  // past to serve, and the feed starts reading at sign-in (ADR-0013). A layout effect, so the backend is
  // attached before any page's (child) effect sends its first request.
  const timeline = useRef<{ epochMs: number; fromMs: number } | null>(null);
  const user = auth.session?.user ?? null;
  useLayoutEffect(() => {
    if (!user) return;
    const fromMs = Date.now();
    const epochMs = fromMs - HISTORY_MS;
    timeline.current = { epochMs, fromMs };
    relay.reset();
    mockServer?.attach({ epochMs, link: relay, user });
    return () => {
      relay.reset();
      mockServer?.detach();
    };
    // Attach once per sign-in (the user object is replaced on every token refresh).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signedIn, mockServer, relay]);

  useEffect(() => {
    if (!signedIn) return;
    // Read here, not during render: after signing in, this layout first renders before the address bar
    // shows the new URL; effects run after the router has updated it.
    const load = syntheticLoad();
    const { ingestBatch, setConnection, reset } = store.getState();
    reset();
    const fromMs = timeline.current?.fromMs ?? Date.now();
    const epochMs = timeline.current?.epochMs ?? fromMs - HISTORY_MS;
    const handlers = {
      onBatch: (batch: FeedBatch) => {
        const t0 = performance.now();
        ingestBatch(batch.frames, batch.model);
        for (const fn of listeners) fn(batch);
        recordTiming("feed-batch", performance.now() - t0);
      },
      onState: setConnection,
    };

    const mainThreadFeed = (): Feed => {
      const source =
        injected ??
        (publicConfig.dataSource === "live"
          ? createLiveSource({
              url: publicConfig.wsUrl,
              getAccessToken: auth.getAccessToken,
              refresh: auth.refresh,
            })
          : withSyntheticLoad(
              createMockSource({ loadFlight: () => fetchFlight(), epochMs, fromMs, control }),
              load,
            ));
      relay.connect(control);
      return createPipelineFeed(source);
    };
    const control = new MockControl();

    let stop: () => void;
    if (injected || typeof Worker === "undefined") {
      stop = mainThreadFeed().start(handlers);
    } else {
      const feed = createWorkerFeed({
        dataSource: publicConfig.dataSource,
        wsUrl: publicConfig.wsUrl,
        flightUrl: new URL("/mock/flight.json", window.location.href).toString(),
        load,
        epochMs,
        fromMs,
        getAccessToken: auth.getAccessToken,
        refresh: auth.refresh,
        onWorkerError: () => {
          // The worker script could not run: keep the page working on the main thread.
          setWorkerFailed(true);
          stop = mainThreadFeed().start(handlers);
        },
      });
      stop = feed.start(handlers);
      relay.connect(feed.mock);
    }
    return () => stop();
    // auth callbacks are stable for a session; restart only when signing in or out
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signedIn, injected, store, listeners, relay]);

  // While the API is unreachable, probe it every few seconds: a successful call clears the banner.
  useEffect(() => {
    if (apiReachable || api.kind !== "live" || !signedIn) return;
    const h = window.setInterval(() => {
      api.listAlerts({ limit: 1 }).catch(() => undefined);
    }, OFFLINE_PROBE_MS);
    return () => window.clearInterval(h);
  }, [apiReachable, api, signedIn]);

  const [subscribe] = useState(() => (fn: BatchListener) => {
    listeners.add(fn);
    return () => {
      listeners.delete(fn);
    };
  });

  return (
    <LiveContext.Provider value={{ store, subscribe, inWorker, api, apiReachable }}>
      {children}
    </LiveContext.Provider>
  );
}

function useLiveContext(): LiveContextValue {
  const ctx = useContext(LiveContext);
  if (!ctx) throw new Error("useLive outside <LiveProvider>");
  return ctx;
}

export function useLive<T>(selector: (s: LiveState) => T): T {
  return useStore(useLiveContext().store, selector);
}

/** The store itself, for code that reads it outside render (the particle engine). */
export function useLiveStore(): LiveStore {
  return useLiveContext().store;
}

/** Feed batches as they arrive (not through React state); returns the unsubscribe function. */
export function useFeedSubscription(): LiveContextValue["subscribe"] {
  return useLiveContext().subscribe;
}

/** Synthetic extra msg/s from `?load=` (mock only), 0 otherwise. */
function syntheticLoad(): number {
  return publicConfig.dataSource === "live" ? 0 : parseLoad(window.location.search);
}

/** The backend the pages query: the mock server or the REST client. */
export function useApi(): SentinelApi {
  return useLiveContext().api;
}

/** False while the REST API cannot be reached (live mode only; the mock is always reachable). */
export function useApiReachable(): boolean {
  return useLiveContext().apiReachable;
}

export type { OfflineReason } from "./offline";

/**
 * Why the dashboard is offline, or null: the REST API cannot be reached, or the live feed lost its connection
 * (live mode). Pages keep showing the last data; actions that change state wait until it is back.
 */
export function useOffline(): OfflineReason | null {
  const { apiReachable, api } = useLiveContext();
  const connection = useLive((s) => s.connection);
  return offlineReason(api.kind, apiReachable, connection);
}

export function useFeedInfo(): { load: number; inWorker: boolean } {
  const { inWorker } = useLiveContext();
  // Re-read on render: the page renders ten times a second from the feed, so this catches up with the URL.
  const load = useClientValue(syntheticLoad, 0);
  return { load, inWorker };
}
