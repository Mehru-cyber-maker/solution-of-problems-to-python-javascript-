"use client";

import { useEffect, useState, type ReactNode } from "react";

import { createPipelineFeed, type FeedBatch } from "@/lib/airspace/feed";
import { LiveContext, useApi, useApiReachable } from "@/lib/data/LiveProvider";
import { createLiveStore } from "@/lib/data/store";
import type { AgentStep, Alert, MessageEnvelope } from "@/lib/data/types";
import { createReplaySource, type ReplayClock } from "@/lib/forensics/replay";

type Listener = (b: FeedBatch) => void;

/**
 * A feed scope for the forensics replay: its own store and airspace pipeline, fed by the replay source instead
 * of the live feed, so the airspace view and everything under it shows the recorded window. Remount it (new
 * `key`) after a seek: the model starts again from the new position.
 */
export function ReplayScope({
  messages,
  alerts,
  steps,
  clock,
  children,
}: {
  messages: readonly MessageEnvelope[];
  alerts: readonly Alert[];
  steps: readonly AgentStep[];
  clock: ReplayClock;
  children: ReactNode;
}) {
  const api = useApi();
  const apiReachable = useApiReachable();
  const [store] = useState(createLiveStore);
  const [listeners] = useState(() => new Set<Listener>());
  const [subscribe] = useState(() => (fn: Listener) => {
    listeners.add(fn);
    return () => {
      listeners.delete(fn);
    };
  });

  useEffect(() => {
    const { ingestBatch, setConnection, reset } = store.getState();
    reset();
    const feed = createPipelineFeed(createReplaySource(messages, alerts, steps, clock));
    return feed.start({
      onBatch: (batch) => {
        ingestBatch(batch.frames, batch.model);
        for (const fn of listeners) fn(batch);
      },
      onState: setConnection,
    });
  }, [store, listeners, messages, alerts, steps, clock]);

  return (
    <LiveContext.Provider value={{ store, subscribe, inWorker: false, api, apiReachable }}>
      {children}
    </LiveContext.Provider>
  );
}
