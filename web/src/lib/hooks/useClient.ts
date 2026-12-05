"use client";

import { useSyncExternalStore } from "react";

const noop = () => () => undefined;

/**
 * Reads a browser-only value without a hydration mismatch: the server render (and hydration) sees
 * `serverValue`, the browser then re-renders with `read()`. `read` must return a stable value.
 */
export function useClientValue<T>(read: () => T, serverValue: T): T {
  return useSyncExternalStore(noop, read, () => serverValue);
}

/** False during the server render and hydration, true afterwards. */
export function useHydrated(): boolean {
  return useClientValue(() => true, false);
}
