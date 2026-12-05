"use client";

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { useStore } from "zustand";

import { createPipelineFeed, type Feed, type FeedBatch } from "@/lib/airspace/feed";
import { createWorkerFeed } from "@/lib/airspace/workerFeed";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useClientValue } from "@/lib/hooks/useClient";
import { recordTiming } from "@/lib/perf";
import { publicConfig } from "@/lib/publicConfig";

import { createLiveSource } from "./live";
import { parseLoad, withSyntheticLoad } from "./mock/load";
import { createMockSource, fetchFlight } from "./mock/source";
import { createLiveStore, type LiveState, type LiveStore } from "./store";
import type { DataSource } from "./types";

type BatchListener = (batch: FeedBatch) => void;

interface LiveContextValue {
  store: LiveStore;
  /** Every feed batch, for consumers that must not go through React state (the particle engine). */
  subscribe: (fn: BatchListener) => () => void;
  inWorker: boolean;
}

const LiveContext = createContext<LiveContextValue | null>(null);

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
  const inWorker = !injected && workerSupported && !workerFailed;
  const signedIn = auth.session !== null;

  useEffect(() => {
    if (!signedIn) return;
    // Read here, not during render: after signing in, this layout first renders before the address bar
    // shows the new URL; effects run after the router has updated it.
    const load = syntheticLoad();
    const { ingestBatch, setConnection, reset } = store.getState();
    reset();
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
          : withSyntheticLoad(createMockSource({ loadFlight: () => fetchFlight() }), load));
      return createPipelineFeed(source);
    };

    let stop: () => void;
    if (injected || typeof Worker === "undefined") {
      stop = mainThreadFeed().start(handlers);
    } else {
      const feed = createWorkerFeed({
        dataSource: publicConfig.dataSource,
        wsUrl: publicConfig.wsUrl,
        flightUrl: new URL("/mock/flight.json", window.location.href).toString(),
        load,
        getAccessToken: auth.getAccessToken,
        refresh: auth.refresh,
        onWorkerError: () => {
          // The worker script could not run: keep the page working on the main thread.
          setWorkerFailed(true);
          stop = mainThreadFeed().start(handlers);
        },
      });
      stop = feed.start(handlers);
    }
    return () => stop();
    // auth callbacks are stable for a session; restart only when signing in or out
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signedIn, injected, store, listeners]);

  const [subscribe] = useState(() => (fn: BatchListener) => {
    listeners.add(fn);
    return () => {
      listeners.delete(fn);
    };
  });

  return (
    <LiveContext.Provider value={{ store, subscribe, inWorker }}>{children}</LiveContext.Provider>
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

export function useFeedInfo(): { load: number; inWorker: boolean } {
  const { inWorker } = useLiveContext();
  // Re-read on render: the page renders ten times a second from the feed, so this catches up with the URL.
  const load = useClientValue(syntheticLoad, 0);
  return { load, inWorker };
}
