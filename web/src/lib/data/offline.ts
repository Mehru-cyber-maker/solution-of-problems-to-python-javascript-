import type { ConnectionState } from "./types";

export type OfflineReason = "api" | "feed";

/**
 * Live mode only: the REST API cannot be reached ("api"), or the `/ws/live` feed lost its connection ("feed").
 * Connecting for the first time is not offline; the mock backend never is.
 */
export function offlineReason(
  kind: "mock" | "live",
  apiReachable: boolean,
  connection: ConnectionState,
): OfflineReason | null {
  if (kind !== "live") return null;
  if (!apiReachable) return "api";
  return connection === "reconnecting" || connection === "closed" ? "feed" : null;
}
