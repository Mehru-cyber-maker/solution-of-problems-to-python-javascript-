"use client";

import Link from "next/link";
import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

import {
  LAYERS,
  LIKELIHOOD_LABEL,
  SEVERITY_LABEL,
  scenarioCommand,
  scenarioId,
  type Component,
  type ComponentDetail,
  type ComponentShap,
  type DemoRunOut,
  type DemoScenarioOut,
  type DetectionMetrics,
  type Threat,
} from "@/lib/anatomy/model";

import { Badge, type Tone } from "../ui/Badge";
import { Icon } from "../ui/Icon";
import { ReasonForm } from "../ui/ReasonForm";
import { ATTACK_LABEL, STATUS } from "../ui/labels";

export const TABS = ["overview", "threats", "demo", "detection", "mitigation"] as const;
export type Tab = (typeof TABS)[number];
const TAB_LABEL: Record<Tab, string> = {
  overview: "Overview",
  threats: "Threats",
  demo: "Attack demo",
  detection: "Detection",
  mitigation: "Mitigation",
};
const SEVERITY_TONE: Record<Threat["severity"], Tone> = {
  I: "malicious",
  II: "malicious",
  III: "warning",
  IV: "neutral",
};
const LAYER_LABEL: Record<(typeof LAYERS)[number], string> = {
  prevent: "Prevent",
  detect: "Detect",
  respond: "Respond",
  recover: "Recover",
};

export interface DemoState {
  /** null: demo mode is off (or the user may not see it). */
  scenarios: DemoScenarioOut[] | null;
  run: DemoRunOut | null;
  isAdmin: boolean;
  mock: boolean;
  onRun: (scenarioId: string, reason: string) => Promise<unknown>;
}

const fmt = (v: number | null, digits = 3) => (v === null ? "—" : v.toFixed(digits));
const pct = (v: number | null) => (v === null ? "—" : `${Math.round(v * 100)}%`);
const time = (ts: number) => new Date(ts * 1000).toISOString().slice(11, 19);

export function ComponentPanel({
  component,
  detail,
  shap,
  threat,
  tab,
  demo,
  reduced,
  mock,
  onTab,
  onThreat,
  onClose,
}: {
  component: Component;
  detail: ComponentDetail | undefined;
  shap: ComponentShap | undefined;
  threat: Threat | undefined;
  tab: Tab;
  demo: DemoState;
  reduced: boolean;
  mock: boolean;
  onTab: (tab: Tab) => void;
  onThreat: (threatId: string) => void;
  onClose: () => void;
}) {
  const base = useId();
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const onKey = (e: KeyboardEvent, i: number) => {
    const dir = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!dir) return;
    e.preventDefault();
    const next = (i + dir + TABS.length) % TABS.length;
    onTab(TABS[next]!);
    tabRefs.current[next]?.focus();
  };
  const risk = detail?.risk;

  return (
    <section
      aria-labelledby={`${base}-title`}
      className="glass flex min-h-0 flex-col overflow-hidden"
      data-testid="component-panel"
      data-component={component.id}
    >
      <header className="flex items-start gap-2 border-b border-line p-3">
        <div className="min-w-0 flex-1">
          <h2 id={`${base}-title`} className="font-display text-lg font-semibold">
            {component.name}
          </h2>
          <p className="text-xs text-ink-muted">{component.role}</p>
        </div>
        {risk && risk.level !== "none" ? (
          <Badge tone={risk.level === "low" ? "warning" : "malicious"} icon="warning">
            {risk.level} risk
          </Badge>
        ) : null}
        <button
          type="button"
          className="btn-ghost -mr-1 -mt-1 shrink-0"
          onClick={onClose}
          aria-label="Close the panel and zoom out (Esc)"
        >
          <Icon name="close" width={18} height={18} />
        </button>
      </header>
      <div role="tablist" aria-label="Component details" className="flex flex-wrap gap-1 p-2">
        {TABS.map((t, i) => (
          <button
            key={t}
            ref={(el) => void (tabRefs.current[i] = el)}
            type="button"
            role="tab"
            id={`${base}-tab-${t}`}
            aria-selected={tab === t}
            aria-controls={`${base}-panel`}
            tabIndex={tab === t ? 0 : -1}
            onClick={() => onTab(t)}
            onKeyDown={(e) => onKey(e, i)}
            className={`rounded-full px-3 py-1 text-xs font-medium ${
              tab === t
                ? "bg-normal/20 text-ink ring-1 ring-normal/60"
                : "text-ink-muted hover:text-ink"
            }`}
          >
            {TAB_LABEL[t]}
          </button>
        ))}
      </div>
      <div
        role="tabpanel"
        id={`${base}-panel`}
        aria-labelledby={`${base}-tab-${tab}`}
        tabIndex={0}
        className="min-h-0 flex-1 overflow-y-auto px-3 pb-4 text-sm"
        data-testid={`tab-${tab}`}
      >
        {tab === "overview" ? (
          <Overview component={component} />
        ) : tab === "threats" ? (
          <Threats component={component} threat={threat} onThreat={onThreat} onTab={onTab} />
        ) : (
          <>
            <ThreatPicker component={component} threat={threat} onThreat={onThreat} />
            {!threat ? null : tab === "demo" ? (
              <Demo threat={threat} detail={detail} demo={demo} reduced={reduced} />
            ) : tab === "detection" ? (
              <Detection
                component={component}
                threat={threat}
                detail={detail}
                shap={shap}
                mock={mock}
              />
            ) : (
              <Mitigation threat={threat} />
            )}
          </>
        )}
      </div>
    </section>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-3">
      <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-ink-subtle">
        {title}
      </h3>
      {children}
    </section>
  );
}

function Chips({ items, empty = "none" }: { items: readonly string[]; empty?: string }) {
  if (items.length === 0) return <p className="text-ink-muted">{empty}</p>;
  return (
    <ul className="flex flex-wrap gap-1">
      {items.map((m) => (
        <li
          key={m}
          className="rounded border border-line bg-sunken/60 px-1.5 py-0.5 font-mono text-[12px]"
        >
          {m}
        </li>
      ))}
    </ul>
  );
}

function Overview({ component: c }: { component: Component }) {
  return (
    <>
      <Section title="Typical hardware">
        <ul className="list-inside list-disc text-ink-muted">
          {(c.hardware ?? []).map((h) => (
            <li key={h}>{h}</li>
          ))}
        </ul>
      </Section>
      <Section title="MAVLink out (to the ground station)">
        <Chips items={c.mavlink_out} />
      </Section>
      <Section title="MAVLink in (commands it obeys)">
        <Chips items={c.mavlink_in} />
      </Section>
      <Section title="Related PX4 parameters">
        <Chips items={c.px4_params} />
      </Section>
    </>
  );
}

function SimBadge({ t }: { t: Threat }) {
  return t.simulated ? (
    <Badge tone="normal" icon="play">
      Simulated
    </Badge>
  ) : (
    <Badge tone="neutral" icon="reports">
      Not simulated
    </Badge>
  );
}

function SeverityBadge({ t }: { t: Threat }) {
  return (
    <Badge tone={SEVERITY_TONE[t.severity]} icon="shield">
      Sev {t.severity} · {SEVERITY_LABEL[t.severity]}
    </Badge>
  );
}

function Threats({
  component,
  threat,
  onThreat,
  onTab,
}: {
  component: Component;
  threat: Threat | undefined;
  onThreat: (id: string) => void;
  onTab: (tab: Tab) => void;
}) {
  return (
    <ul className="mt-2 flex flex-col gap-2" data-testid="threat-list">
      {component.threats.map((t) => (
        <li
          key={t.threat_id}
          data-threat={t.threat_id}
          className={`rounded-xl border p-2.5 ${
            threat?.threat_id === t.threat_id ? "border-normal/60 bg-normal/5" : "border-line"
          }`}
        >
          <p className="font-mono text-[11px] text-ink-subtle">{t.threat_id}</p>
          <p className="font-medium">{t.name}</p>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            <SeverityBadge t={t} />
            <Badge tone="neutral" icon="layers">
              Likelihood {t.likelihood} · {LIKELIHOOD_LABEL[t.likelihood]}
            </Badge>
            <SimBadge t={t} />
          </div>
          <p className="mt-1.5 text-xs text-ink-muted">
            Mission impact: {t.impact_tags.map((x) => x.replaceAll("_", " ")).join(", ")}
          </p>
          <button
            type="button"
            className="btn mt-2"
            onClick={() => {
              onThreat(t.threat_id);
              onTab("demo");
            }}
          >
            {t.simulated ? "Show the attack demo" : "Read the background"}
          </button>
        </li>
      ))}
    </ul>
  );
}

function ThreatPicker({
  component,
  threat,
  onThreat,
}: {
  component: Component;
  threat: Threat | undefined;
  onThreat: (id: string) => void;
}) {
  const id = useId();
  return (
    <div className="mt-1 flex flex-col gap-1">
      <label htmlFor={id} className="text-xs text-ink-muted">
        Threat
      </label>
      <select
        id={id}
        className="rounded-lg border border-line bg-sunken px-2 py-1.5 text-sm"
        value={threat?.threat_id ?? ""}
        onChange={(e) => onThreat(e.target.value)}
        data-testid="threat-picker"
      >
        {component.threats.map((t) => (
          <option key={t.threat_id} value={t.threat_id}>
            {t.threat_id} · {t.simulated ? "" : "(not simulated) "}
            {t.name}
          </option>
        ))}
      </select>
    </div>
  );
}

function metricsFor(detail: ComponentDetail | undefined, t: Threat): DetectionMetrics | undefined {
  return detail?.metrics.per_type.find((m) => m.attack_type === t.attack_type);
}

function Demo({
  threat: t,
  detail,
  demo,
  reduced,
}: {
  threat: Threat;
  detail: ComponentDetail | undefined;
  demo: DemoState;
  reduced: boolean;
}) {
  const command = scenarioCommand(t);
  if (!t.simulated || !command || !t.scenario) {
    return (
      <div data-testid="documented-only">
        <div className="mt-3 flex flex-wrap gap-1.5">
          <SimBadge t={t} />
          <SeverityBadge t={t} />
        </div>
        <Section title="Background">
          <p className="text-ink-muted">{t.background}</p>
        </Section>
        <p className="mt-3 rounded-lg border border-line bg-sunken/60 p-2 text-xs text-ink-muted">
          Documentation only: Sentinel simulates MAVLink-level attacks and nothing else, so there is
          no scenario, command or demo for this threat. The Mitigation tab lists the controls.
        </p>
        <Section title="References">
          <ul className="list-inside list-disc text-ink-muted">
            {t.references.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        </Section>
      </div>
    );
  }
  const m = metricsFor(detail, t);
  const id = scenarioId(t.scenario);
  return (
    <div data-testid="attack-demo">
      <Section title="Scenario command (local simulation only)">
        <CopyCommand command={command} />
      </Section>
      <Section title="MAVLink messages the scenario sends">
        <Chips items={t.mavlink_messages} />
      </Section>
      <Section title="What happens">
        <Timeline key={t.threat_id} threat={t} metrics={m} reduced={reduced} />
      </Section>
      <RunDemo scenarioId={id} demo={demo} />
    </div>
  );
}

function CopyCommand({ command }: { command: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex items-center gap-2">
      <code
        tabIndex={0}
        aria-label={`Command: ${command}`}
        className="min-w-0 flex-1 overflow-x-auto whitespace-nowrap rounded-lg border border-line bg-sunken px-2 py-1.5 font-mono text-[12px]"
      >
        {command}
      </code>
      <button
        type="button"
        className="btn"
        onClick={() => {
          void navigator.clipboard?.writeText(command).then(
            () => setCopied(true),
            () => setCopied(false),
          );
        }}
      >
        {copied ? "Copied" : "Copy"}
      </button>
      <span className="sr-only" aria-live="polite">
        {copied ? "Command copied" : ""}
      </span>
    </div>
  );
}

function Timeline({
  threat: t,
  metrics: m,
  reduced,
}: {
  threat: Threat;
  metrics: DetectionMetrics | undefined;
  reduced: boolean;
}) {
  const detectors = [...t.detection.rules.map((r) => `rule ${r}`), ...t.detection.models];
  const steps = [
    "The scenario starts and writes a start label to mav:labels.",
    `The attacker sends ${t.mavlink_messages.join(", ")} to the sensor proxy.`,
    "The proxy decodes every frame and publishes it to mav:messages.",
    `Detection by ${detectors.join(" and ") || "the model"}: ${
      m?.latency_p95_ms != null
        ? `p95 ${fmt(m.latency_p95_ms, 0)} ms after the attack starts, ${pct(m.detection_rate)} of held-out runs detected (offline evaluation).`
        : "latency not measured for this model."
    }`,
    "An alert lands on mav:alerts, this component glows, and the Sentinel agent investigates.",
    "Any block waits for an admin's approval; the scenario writes its end label.",
  ];
  // Steps light up one by one, then hold the last for two beats; reduced motion shows them all at once.
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (reduced) return;
    const h = setInterval(() => setTick((i) => i + 1), 1_100);
    return () => clearInterval(h);
  }, [reduced]);
  const at = reduced ? steps.length - 1 : Math.min(tick % (steps.length + 2), steps.length - 1);
  return (
    <ol className="flex flex-col gap-1.5" data-testid="attack-timeline">
      {steps.map((s, i) => (
        <li
          key={i}
          aria-current={i === at ? "step" : undefined}
          className={`flex gap-2 rounded-lg border p-1.5 text-xs transition-colors ${
            i === at
              ? "border-normal/60 bg-normal/10 text-ink"
              : i < at
                ? "border-line text-ink"
                : "border-line text-ink-muted"
          }`}
        >
          <span className="tabular w-4 shrink-0 font-mono text-ink-subtle">{i + 1}</span>
          <span>{s}</span>
        </li>
      ))}
    </ol>
  );
}

function RunDemo({ scenarioId: id, demo }: { scenarioId: string; demo: DemoState }) {
  const [open, setOpen] = useState(false);
  const available = demo.scenarios?.some((s) => s.scenario_id === id) ?? false;
  if (!demo.isAdmin || !available) {
    return (
      <p className="mt-3 text-xs text-ink-muted" data-testid="demo-unavailable">
        {demo.isAdmin
          ? "Run demo is off: the backend runs this only with DEMO_MODE=true."
          : "An admin can run this scenario from here when the backend runs with DEMO_MODE=true."}
      </p>
    );
  }
  const running = demo.run?.status === "running";
  return (
    <div className="mt-3" data-testid="run-demo">
      {demo.run ? (
        <p className="mb-2 text-xs text-ink-muted" aria-live="polite" data-testid="demo-status">
          Last demo: {demo.run.scenario_id} · {demo.run.status} since {time(demo.run.started_at)}{" "}
          UTC
          {demo.run.exit_code !== null ? ` · exit ${demo.run.exit_code}` : ""}
        </p>
      ) : null}
      {demo.mock ? (
        <p className="mb-2 text-xs text-ink-muted">
          Mock mode sends no traffic: the run is recorded, and the scripted feed replays its own
          attacks.
        </p>
      ) : null}
      {open ? (
        <ReasonForm
          title={`Run ${id} against the local simulation`}
          confirm="Run demo"
          testId="demo-form"
          onCancel={() => setOpen(false)}
          onSubmit={async (reason) => {
            await demo.onRun(id, reason);
            setOpen(false);
          }}
        >
          <p className="text-xs text-ink-muted">
            Runs the catalogued scenario file only, on localhost, within the simulator&apos;s rate
            and duration caps. The run and your reason are audited.
          </p>
        </ReasonForm>
      ) : (
        <button
          type="button"
          className="btn border-normal/60 font-medium text-normal"
          disabled={running}
          onClick={() => setOpen(true)}
        >
          {running ? "A demo is running…" : "Run demo"}
        </button>
      )}
    </div>
  );
}

function Detection({
  component,
  threat: t,
  detail,
  shap,
  mock,
}: {
  component: Component;
  threat: Threat;
  detail: ComponentDetail | undefined;
  shap: ComponentShap | undefined;
  mock: boolean;
}) {
  const m = metricsFor(detail, t);
  const risk = detail?.risk;
  const features = (shap?.features ?? [])
    .filter((f) => !t.attack_type || f.attack_type === t.attack_type)
    .slice(0, 8);
  const max = Math.max(...features.map((f) => f.value), 1e-9);
  const share = t.attack_type ? shap?.share[t.attack_type] : undefined;
  const version = detail?.metrics.model_version ?? null;
  return (
    <div data-testid="detection">
      {t.detection.summary ? <p className="mt-3 text-ink-muted">{t.detection.summary}</p> : null}
      <Section title="Signals">
        <Chips items={[...t.detection.features, ...t.detection.rules.map((r) => `rule: ${r}`)]} />
        {t.detection.models.length ? (
          <p className="mt-1 text-xs text-ink-muted">Model: {t.detection.models.join(", ")}</p>
        ) : null}
      </Section>

      <Section title="Live risk">
        {risk ? (
          <div className="flex items-center gap-2" data-testid="risk-gauge">
            <meter
              min={0}
              max={1}
              low={0.4}
              high={0.75}
              optimum={0}
              value={risk.score}
              className="h-2.5 flex-1"
              aria-label="Live risk score"
            />
            <span className="tabular text-xs">
              {risk.level === "none" ? "No active alerts" : `${risk.level} · ${fmt(risk.score, 2)}`}
              {risk.active_alerts ? ` · ${risk.active_alerts} active` : ""}
            </span>
          </div>
        ) : (
          <p className="text-ink-muted">Loading…</p>
        )}
      </Section>

      {t.attack_type ? (
        <Section title={`What the model looks at (${ATTACK_LABEL[t.attack_type]})`}>
          {features.length === 0 ? (
            <p className="text-ink-muted">No SHAP values for this component and attack type.</p>
          ) : (
            <figure>
              <div aria-hidden="true" className="flex flex-col gap-1" data-testid="component-shap">
                {features.map((f) => (
                  <div
                    key={f.feature}
                    className="grid grid-cols-[minmax(6rem,45%)_minmax(0,1fr)_3rem] items-center gap-2"
                  >
                    <span
                      className="truncate font-mono text-[12px] text-ink-muted"
                      title={f.feature}
                    >
                      {f.feature}
                    </span>
                    <span
                      className="h-2.5 rounded-r bg-svc-ml"
                      style={{ width: `${(f.value / max) * 100}%` }}
                    />
                    <span className="tabular text-right font-mono text-[12px]">
                      {f.value.toFixed(2)}
                    </span>
                  </div>
                ))}
              </div>
              <table className="sr-only">
                <caption>Mean absolute SHAP per feature</caption>
                <tbody>
                  {features.map((f) => (
                    <tr key={f.feature}>
                      <th scope="row">{f.feature}</th>
                      <td>{f.value.toFixed(3)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {share !== undefined ? (
                <figcaption className="mt-1 text-xs text-ink-muted">
                  {component.name}: {pct(share)} of the model&apos;s global |SHAP| for this attack
                  type.
                </figcaption>
              ) : null}
            </figure>
          )}
        </Section>
      ) : null}

      {t.attack_type ? (
        <Section title="How well it is detected">
          <table className="w-full text-xs" data-testid="threat-metrics">
            <tbody>
              {(
                [
                  ["Precision", fmt(m?.precision ?? null)],
                  ["Recall", fmt(m?.recall ?? null)],
                  ["F1 (rule baseline)", `${fmt(m?.f1 ?? null)} (${fmt(m?.baseline_f1 ?? null)})`],
                  ["ROC-AUC", fmt(m?.roc_auc ?? null)],
                  ["Runs detected", pct(m?.detection_rate ?? null)],
                  [
                    "Latency p95",
                    m?.latency_p95_ms != null ? `${fmt(m.latency_p95_ms, 0)} ms` : "—",
                  ],
                  [
                    "False alarms / h (all types)",
                    fmt(detail?.metrics.false_alarms_per_hour ?? null, 2),
                  ],
                ] as const
              ).map(([k, v]) => (
                <tr key={k} className="border-b border-line/60">
                  <th scope="row" className="py-1 text-left font-normal text-ink-muted">
                    {k}
                  </th>
                  <td className="tabular py-1 text-right font-mono">{v}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-1 text-[11px] text-ink-subtle">
            Model {version ?? "unknown"} ·{" "}
            {mock
              ? "figures from docs/evaluation.md"
              : "figures from the deployed model's evaluation"}
            {detail?.metrics.synthetic ? " · synthetic training data" : ""} · “—” = not measured
          </p>
        </Section>
      ) : null}

      <Section title="Recent alerts">
        {detail && detail.recent_alerts.length > 0 ? (
          <ul className="flex flex-col gap-1" data-testid="component-alerts">
            {detail.recent_alerts.map((a) => (
              <li key={a.alert_id}>
                <Link
                  href={`/alerts?id=${a.alert_id}`}
                  className="flex flex-wrap items-center gap-2 rounded-lg border border-line px-2 py-1 text-xs hover:border-normal/60"
                >
                  <span className="font-medium">{ATTACK_LABEL[a.attack_type]}</span>
                  <Badge tone={STATUS[a.status].tone} icon={STATUS[a.status].icon}>
                    {STATUS[a.status].label}
                  </Badge>
                  <span className="tabular text-ink-muted">
                    score {a.score.toFixed(2)} · {time(a.ts)} UTC
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-ink-muted">
            {detail ? "No alerts for this component yet." : "Loading…"}
          </p>
        )}
      </Section>
    </div>
  );
}

function Mitigation({ threat: t }: { threat: Threat }) {
  return (
    <div
      className="mt-2 grid gap-2 sm:grid-cols-2 lg:grid-cols-1 xl:grid-cols-2"
      data-testid="mitigations"
    >
      {LAYERS.map((layer) => {
        const items = t.mitigations.filter((x) => x.layer === layer);
        return (
          <section key={layer} className="rounded-xl border border-line p-2.5">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-subtle">
              {LAYER_LABEL[layer]}
            </h3>
            {items.length === 0 ? (
              <p className="mt-1 text-xs text-ink-muted">Nothing listed.</p>
            ) : (
              <ul className="mt-1 flex flex-col gap-1.5">
                {items.map((x) => (
                  <li key={x.text} className="text-xs">
                    <p>{x.text}</p>
                    {x.active ? (
                      <span className="mt-0.5 inline-block">
                        <Badge tone="good" icon="check">
                          Active in this deployment
                        </Badge>
                      </span>
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
          </section>
        );
      })}
    </div>
  );
}
