"use client";

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { useStore } from "zustand";

import { useAuth } from "@/lib/auth/AuthProvider";
import { publicConfig } from "@/lib/publicConfig";

import { createLiveSource } from "./live";
import { createMockSource, fetchFlight } from "./mock/source";
import { createLiveStore, type LiveState, type LiveStore } from "./store";
import type { DataSource } from "./types";

const LiveContext = createContext<LiveStore | null>(null);

/**
 * Starts the data source for signed-in pages and feeds its frames into one store. Frames arrive at most every
 * 100 ms, so the store is updated in batches and React renders at most ten times a second from it.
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
  const signedIn = auth.session !== null;

  useEffect(() => {
    if (!signedIn) return;
    const source =
      injected ??
      (publicConfig.dataSource === "live"
        ? createLiveSource({
            url: publicConfig.wsUrl,
            getAccessToken: auth.getAccessToken,
            refresh: auth.refresh,
          })
        : createMockSource({ loadFlight: () => fetchFlight() }));
    const { ingest, setConnection, reset } = store.getState();
    reset();
    return source.start({ onFrame: (f) => ingest(f), onState: setConnection });
    // auth callbacks are stable for a session; restart only when signing in or out
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signedIn, injected, store]);

  return <LiveContext.Provider value={store}>{children}</LiveContext.Provider>;
}

export function useLive<T>(selector: (s: LiveState) => T): T {
  const store = useContext(LiveContext);
  if (!store) throw new Error("useLive outside <LiveProvider>");
  return useStore(store, selector);
}
