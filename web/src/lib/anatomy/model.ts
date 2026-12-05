/**
 * Drone Anatomy data (docs/drone-anatomy.md, ADR-0015): the component catalogue and the numbers shown for it.
 *
 * The catalogue comes from `src/content/components.json`, generated from `common/dronenet_common/components.yaml`.
 * Live risk, metrics and SHAP are computed exactly as the backend does (`backend/app/components.py`). In mock mode
 * they are fed from `src/content/anatomy-evaluation.json`, which is generated from `docs/evaluation.md`. Nothing
 * here is a hand-typed figure.
 */
import catalogueJson from "@/content/components.json";
import evaluationJson from "@/content/anatomy-evaluation.json";
import type { Returned } from "@/lib/api/client";

export type Component = Returned<"Component">;
export type Threat = Component["threats"][number];
export type ComponentRisk = Returned<"ComponentRisk">;
export type ComponentOut = Returned<"ComponentOut">;
export type ComponentDetail = Returned<"ComponentDetail">;
export type ComponentMetrics = Returned<"ComponentMetrics">;
export type DetectionMetrics = Returned<"DetectionMetrics">;
export type ComponentShap = Returned<"ComponentShap">;
export type DemoScenarioOut = Returned<"DemoScenarioOut">;
export type DemoRunOut = Returned<"DemoRunOut">;
export type AttackType = Returned<"AttackType">;
export type Severity = Threat["severity"];
export type MitigationLayer = Threat["mitigations"][number]["layer"];
type AlertOut = Returned<"AlertOut">;

interface CatalogueFile {
  source: string;
  components: Component[];
  feature_components: Record<string, string[]>;
}
const CATALOGUE = catalogueJson as unknown as CatalogueFile;

export const COMPONENTS: readonly Component[] = CATALOGUE.components;
export const COMPONENT_IDS: readonly string[] = COMPONENTS.map((c) => c.id);
export const FEATURE_COMPONENTS: Readonly<Record<string, readonly string[]>> =
  CATALOGUE.feature_components;

export function getComponent(id: string | null | undefined): Component | undefined {
  return id ? COMPONENTS.find((c) => c.id === id) : undefined;
}

export function findThreat(threatId: string | null | undefined): [Component, Threat] | undefined {
  if (!threatId) return undefined;
  for (const c of COMPONENTS) {
    const t = c.threats.find((x) => x.threat_id === threatId);
    if (t) return [c, t];
  }
  return undefined;
}

/** `scenarios/gps_tampering.yaml` → `gps_tampering` (the ID the demo endpoint takes). */
export function scenarioId(path: string): string {
  const file = path.split("/").pop() ?? path;
  return file.replace(/\.[^.]+$/, "");
}

/** The command a simulated threat's scenario runs (shown with a copy button; never for documented-only threats). */
export function scenarioCommand(t: Threat): string | null {
  return t.simulated && t.scenario ? `python -m attacks run ${t.scenario}` : null;
}

// ── MIL-STD-882E ──────────────────────────────────────────────────────────────────────────────
export const SEVERITY_WEIGHT: Record<Severity, number> = { I: 1, II: 0.75, III: 0.5, IV: 0.25 };
export const SEVERITY_LABEL: Record<Severity, string> = {
  I: "Catastrophic",
  II: "Critical",
  III: "Marginal",
  IV: "Negligible",
};
export const LIKELIHOOD_LABEL: Record<Threat["likelihood"], string> = {
  A: "Frequent",
  B: "Probable",
  C: "Occasional",
  D: "Remote",
  E: "Improbable",
};
export const LAYERS: readonly MitigationLayer[] = ["prevent", "detect", "respond", "recover"];

/** Highest severity weight among the component's threats of that type; II when it lists none. */
export function severityWeight(componentId: string, attackType: string): number {
  const weights = (getComponent(componentId)?.threats ?? [])
    .filter((t) => t.attack_type === attackType)
    .map((t) => SEVERITY_WEIGHT[t.severity]);
  return weights.length ? Math.max(...weights) : SEVERITY_WEIGHT.II;
}

// ── live risk ─────────────────────────────────────────────────────────────────────────────────
export const ACTIVE_STATUSES: readonly AlertOut["status"][] = [
  "open",
  "investigating",
  "awaiting_approval",
];

export function riskLevel(score: number): ComponentRisk["level"] {
  if (score >= 0.75) return "high";
  if (score >= 0.4) return "medium";
  return score > 0 ? "low" : "none";
}

type RiskAlert = Pick<
  AlertOut,
  "alert_id" | "attack_type" | "score" | "affected_components" | "status"
>;

/** Component id → live risk from the alerts that are still active (same rule as the backend). */
export function liveRisk(alerts: readonly RiskAlert[]): Record<string, ComponentRisk> {
  const out: Record<string, ComponentRisk> = {};
  for (const id of COMPONENT_IDS) {
    out[id] = {
      score: 0,
      level: "none",
      active_alerts: 0,
      top_alert_id: null,
      top_attack_type: null,
    };
  }
  for (const a of alerts) {
    if (!ACTIVE_STATUSES.includes(a.status) || a.attack_type === "normal") continue;
    for (const id of a.affected_components ?? []) {
      const r = out[id];
      if (!r) continue;
      r.active_alerts += 1;
      const value = Math.max(0, Math.min(1, a.score)) * severityWeight(id, a.attack_type);
      if (value > r.score) {
        r.score = Math.round(value * 1e4) / 1e4;
        r.top_alert_id = a.alert_id;
        r.top_attack_type = a.attack_type;
      }
    }
  }
  for (const r of Object.values(out)) r.level = riskLevel(r.score);
  return out;
}

// ── metrics and SHAP from an evaluation (the bundle's evaluation.json, or the docs extract) ────────────────
export interface Evaluation {
  model_version?: string | null;
  synthetic?: boolean | null;
  methods?: Record<string, { per_class?: Record<string, Record<string, number | null>> }>;
  latency_ms?: Record<string, { per_type?: Record<string, Record<string, number | null>> }>;
  false_alarms?: Record<string, { per_hour?: number | null }>;
  shap_global?: Record<string, Record<string, number>>;
}

/** The figures generated from docs/evaluation.md (mock mode). */
export const DOCS_EVALUATION = evaluationJson as Evaluation & { source: string };

const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

/** Attack types of the component's simulated threats, in catalogue order, once each. */
export function componentAttackTypes(componentId: string): AttackType[] {
  const out: AttackType[] = [];
  for (const t of getComponent(componentId)?.threats ?? []) {
    if (t.simulated && t.attack_type && !out.includes(t.attack_type)) out.push(t.attack_type);
  }
  return out;
}

export function detectionMetrics(ev: Evaluation | null, attackType: AttackType): DetectionMetrics {
  const cls = ev?.methods?.policy?.per_class?.[attackType];
  const lat = ev?.latency_ms?.policy?.per_type?.[attackType];
  const support = num(cls?.support);
  return {
    attack_type: attackType,
    precision: num(cls?.precision),
    recall: num(cls?.recall),
    f1: num(cls?.f1),
    roc_auc: num(cls?.roc_auc),
    support: support === null ? null : Math.round(support),
    baseline_f1: num(ev?.methods?.baseline?.per_class?.[attackType]?.f1),
    detection_rate: num(lat?.detection_rate),
    latency_p50_ms: num(lat?.p50_ms),
    latency_p95_ms: num(lat?.p95_ms),
  };
}

export function componentMetrics(componentId: string, ev: Evaluation | null): ComponentMetrics {
  return {
    model_version: ev?.model_version ?? null,
    synthetic: ev?.synthetic ?? null,
    false_alarms_per_hour: num(ev?.false_alarms?.policy?.per_hour),
    per_type: componentAttackTypes(componentId).map((t) => detectionMetrics(ev, t)),
  };
}

/** |SHAP| grouped by component: each feature's value split equally across its tags, largest first. */
export function shapByComponent(pairs: Iterable<[string, number]>): Record<string, number> {
  const acc: Record<string, number> = {};
  for (const [feature, value] of pairs) {
    const tags = FEATURE_COMPONENTS[feature] ?? [];
    for (const c of tags) acc[c] = (acc[c] ?? 0) + Math.abs(value) / tags.length;
  }
  return Object.fromEntries(
    Object.entries(acc).sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1)),
  );
}

const ATTACK_TYPES = new Set<string>([
  "normal",
  "command_injection",
  "replay",
  "flooding",
  "spoofed_sysid",
  "gps_tampering",
  "param_tampering",
  "mission_tampering",
  "telemetry_tampering",
]);
const round = (v: number, d: number) => Math.round(v * 10 ** d) / 10 ** d;

export function componentShap(componentId: string, ev: Evaluation | null): ComponentShap {
  const share: Record<string, number> = {};
  const byComponent: Record<string, Record<string, number>> = {};
  const features: ComponentShap["features"] = [];
  for (const [atype, values] of Object.entries(ev?.shap_global ?? {})) {
    if (!ATTACK_TYPES.has(atype)) continue;
    const pairs = Object.entries(values).filter((p): p is [string, number] => num(p[1]) !== null);
    const grouped = shapByComponent(pairs);
    byComponent[atype] = Object.fromEntries(
      Object.entries(grouped).map(([c, v]) => [c, round(v, 5)]),
    );
    const total = Object.values(grouped).reduce((s, v) => s + v, 0);
    const mine = grouped[componentId];
    if (total > 0 && mine !== undefined) share[atype] = round(mine / total, 4);
    for (const [f, v] of pairs) {
      const tags = FEATURE_COMPONENTS[f] ?? [];
      if (tags.includes(componentId)) {
        features.push({
          feature: f,
          attack_type: atype as AttackType,
          value: v,
          components: [...tags],
        });
      }
    }
  }
  features.sort(
    (a, b) =>
      b.value - a.value ||
      (a.attack_type < b.attack_type ? -1 : a.attack_type > b.attack_type ? 1 : 0) ||
      (a.feature < b.feature ? -1 : 1),
  );
  return {
    component_id: componentId,
    model_version: ev?.model_version ?? null,
    share,
    features,
    by_component: byComponent,
  };
}

/** Scenarios the demo may run: the catalogue's simulated threats, one entry per scenario file. */
export function demoScenarios(): DemoScenarioOut[] {
  const out = new Map<string, DemoScenarioOut>();
  for (const c of COMPONENTS) {
    for (const t of c.threats) {
      if (!t.simulated || !t.scenario || !t.attack_type) continue;
      const id = scenarioId(t.scenario);
      const e = out.get(id) ?? {
        scenario_id: id,
        scenario: t.scenario,
        attack_type: t.attack_type,
        threat_ids: [],
        component_ids: [],
      };
      e.threat_ids.push(t.threat_id);
      if (!e.component_ids.includes(c.id)) e.component_ids.push(c.id);
      out.set(id, e);
    }
  }
  return [...out.values()];
}

/** Deep link to a component (and optionally a threat) on the anatomy page. */
export function anatomyHref(componentId: string, threatId?: string | null): string {
  const q = new URLSearchParams({ component: componentId });
  if (threatId) q.set("threat", threatId);
  return `/anatomy?${q.toString()}`;
}

/** The component's threat an alert of `attackType` most likely is (simulated threats first, then the highest severity). */
export function threatFor(
  componentId: string,
  attackType: string | null | undefined,
): Threat | undefined {
  if (!attackType) return undefined;
  const order: Severity[] = ["I", "II", "III", "IV"];
  return (getComponent(componentId)?.threats ?? [])
    .filter((t) => t.attack_type === attackType)
    .sort(
      (a, b) =>
        Number(b.simulated) - Number(a.simulated) ||
        order.indexOf(a.severity) - order.indexOf(b.severity),
    )[0];
}
