"use client";

import { useCallback, useEffect, useEffectEvent, useState } from "react";

import type { SentinelApi } from "@/lib/api/sentinel";
import { useApi } from "@/lib/data/LiveProvider";

export interface ApiData<T> {
  data: T | undefined;
  error: Error | null;
  /** True until the data for the current key has arrived (the previous key's data stays visible meanwhile). */
  loading: boolean;
  reload: () => void;
}

/**
 * Loads data from the backend (or the mock backend) and reloads it whenever `key` changes or `reload()` is
 * called. `key: null` loads nothing. Responses for an older key are ignored.
 */
export function useApiData<T>(
  key: string | null,
  load: (api: SentinelApi) => Promise<T>,
): ApiData<T> {
  const api = useApi();
  const [state, setState] = useState<{
    key: string | null;
    data: T | undefined;
    error: Error | null;
  }>({ key: null, data: undefined, error: null });
  const [version, setVersion] = useState(0);

  const fetchNow = useEffectEvent((signal: { cancelled: boolean }) => {
    if (!api || key === null) return;
    load(api).then(
      (data) => {
        if (!signal.cancelled) setState({ key, data, error: null });
      },
      (error: unknown) => {
        if (!signal.cancelled)
          setState((s) => ({
            key,
            data: s.data,
            error: error instanceof Error ? error : new Error(String(error)),
          }));
      },
    );
  });

  useEffect(() => {
    const signal = { cancelled: false };
    fetchNow(signal);
    return () => {
      signal.cancelled = true;
    };
  }, [api, key, version]);

  const reload = useCallback(() => setVersion((v) => v + 1), []);
  return {
    data: state.data,
    error: state.key === key ? state.error : null,
    loading: state.key !== key,
    reload,
  };
}
