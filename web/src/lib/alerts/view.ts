/**
 * Merging what the Alerts page loads from the backend with what arrives on the live feed: the feed is newer, so
 * its copy of an alert wins, and its steps join the loaded ones (both are idempotent, at-least-once data).
 */
import type { AlertOut } from "@/lib/api/sentinel";
import type { AgentStep, Alert } from "@/lib/data/types";

export interface AlertFilter {
  status?: Alert["status"];
  attack_type?: Alert["attack_type"];
  drone_id?: number;
}

/** The REST shape back to the contract shape (openapi-fetch turns the SHAP tuples into arrays). */
export function toAlert(a: AlertOut): Alert {
  const [first, ...rest] = a.evidence_msg_ids;
  return {
    schema_version: 1,
    alert_id: a.alert_id,
    ts: a.ts,
    drone_id: a.drone_id,
    attack_type: a.attack_type,
    score: a.score,
    evidence_msg_ids: [first ?? "", ...rest],
    shap_top_features: a.shap_top_features.map((p) => [String(p[0]), Number(p[1])]),
    model_version: a.model_version,
    affected_components: [...a.affected_components],
    status: a.status,
  };
}

export const matches = (a: Alert, f: AlertFilter) =>
  (f.status === undefined || a.status === f.status) &&
  (f.attack_type === undefined || a.attack_type === f.attack_type) &&
  (f.drone_id === undefined || a.drone_id === f.drone_id);

/** Loaded alerts updated by the feed, plus feed-only alerts that match the filter; newest first. */
export function mergeAlerts(
  loaded: readonly Alert[],
  live: Readonly<Record<string, Alert>>,
  filter: AlertFilter,
): Alert[] {
  const by = new Map<string, Alert>();
  for (const a of loaded) by.set(a.alert_id, live[a.alert_id] ?? a);
  for (const a of Object.values(live)) if (!by.has(a.alert_id)) by.set(a.alert_id, a);
  return [...by.values()]
    .filter((a) => matches(a, filter))
    .sort((a, b) => b.ts - a.ts || (a.alert_id < b.alert_id ? 1 : -1));
}

/** Step lists merged by step_id and ordered by seq. */
export function mergeSteps(...lists: readonly (readonly AgentStep[] | undefined)[]): AgentStep[] {
  const by = new Map<string, AgentStep>();
  for (const list of lists) for (const s of list ?? []) by.set(s.step_id, s);
  return [...by.values()].sort((a, b) => a.seq - b.seq);
}

/** IDs of the feed's runs about this alert (investigations and chats name it in their first steps). */
export function liveRunsFor(
  alertId: string,
  runs: Readonly<Record<string, readonly AgentStep[]>>,
): string[] {
  return Object.entries(runs)
    .filter(([, steps]) => steps.some((s) => s.data.alert_id === alertId))
    .map(([id]) => id);
}

export const isClosed = (status: Alert["status"]) =>
  status === "resolved" || status === "dismissed";
