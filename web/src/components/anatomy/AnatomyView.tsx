"use client";

import dynamic from "next/dynamic";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useEffectEvent, useMemo, useState } from "react";

import {
  COMPONENTS,
  findThreat,
  getComponent,
  liveRisk,
  threatFor,
  type ComponentRisk,
  type Threat,
} from "@/lib/anatomy/model";
import { OVERVIEW, XRAY, focusPreset, type ZoomLevel } from "@/lib/anatomy/scene";
import { ApiError } from "@/lib/api/sentinel";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApi, useLive } from "@/lib/data/LiveProvider";
import { useApiData } from "@/lib/hooks/useApiData";
import { useReducedMotion } from "@/lib/hooks/useReducedMotion";
import { useRenderMode } from "@/lib/hooks/useRenderMode";

import { Badge } from "../ui/Badge";
import { ATTACK_LABEL } from "../ui/labels";
import { Anatomy2D } from "./Anatomy2D";
import type { CameraRequest } from "./AnatomyCanvas";
import { ComponentPanel, type Tab } from "./ComponentPanel";
import { GhostDrone } from "./GhostDrone";

// three.js loads only when the 3D view is used.
const AnatomyCanvas = dynamic(() => import("./AnatomyCanvas"), { ssr: false });

const ACTIVE = new Set(["open", "investigating", "awaiting_approval"]);
const LEVEL_LABEL: Record<ZoomLevel, string> = { 0: "Overview", 1: "X-ray", 2: "Focus" };

function riskText(r: ComponentRisk | undefined): string {
  if (!r || r.level === "none") return "no active alerts";
  return `${r.level} risk, ${r.active_alerts} active alert${r.active_alerts === 1 ? "" : "s"}`;
}

/**
 * Drone Anatomy (FR-56, docs/drone-anatomy.md): a zoomable drone, its hardware components, their threats and how
 * Sentinel detects them. Selection lives in the URL (`?component=&threat=`) so the Alerts page and agent reports
 * can link straight to a part. Keyboard: Tab through the component list, Enter focuses one, Esc zooms out.
 */
export function AnatomyView() {
  const api = useApi();
  const auth = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const render = useRenderMode();
  const reduced = useReducedMotion();
  const isAdmin = auth.session?.user.role === "admin";

  // ── selection from the URL ────────────────────────────────────────────────────────────────────
  const threatParam = params.get("threat");
  const fromThreat = findThreat(threatParam);
  const selected = getComponent(params.get("component"))?.id ?? fromThreat?.[0].id ?? null;
  const component = getComponent(selected);

  const setSelection = useCallback(
    (componentId: string | null, threatId: string | null = null) => {
      const next = new URLSearchParams(params.toString());
      if (componentId) next.set("component", componentId);
      else next.delete("component");
      if (threatId) next.set("threat", threatId);
      else next.delete("threat");
      const q = next.toString();
      router.replace(q ? `${pathname}?${q}` : pathname, { scroll: false });
    },
    [params, pathname, router],
  );

  // ── live risk: the API's answer, refreshed whenever the live feed's active alerts change ───────────
  const liveAlerts = useLive((s) => s.alerts);
  const signature = useMemo(() => {
    const all = Object.values(liveAlerts);
    const active = all.filter((a) => ACTIVE.has(a.status)).length;
    const latest = Math.max(0, ...all.map((a) => a.ts));
    return `${active}:${all.length}:${latest}`;
  }, [liveAlerts]);
  const list = useApiData(api ? `components:${signature}` : null, (a) => a.listComponents());
  const risk = useMemo(() => {
    const fromApi: Record<string, ComponentRisk> = Object.fromEntries(
      (list.data ?? []).map((c) => [c.component.id, c.risk]),
    );
    // Alerts that reached the live feed before the next API answer already count (FR-56: glow within 1 s).
    const fromFeed = liveRisk(Object.values(liveAlerts));
    const out: Record<string, ComponentRisk> = {};
    for (const c of COMPONENTS) {
      const a = fromApi[c.id];
      const b = fromFeed[c.id];
      out[c.id] = !a ? b! : !b || a.score >= b.score ? a : b;
    }
    return out;
  }, [list.data, liveAlerts]);

  const detail = useApiData(selected ? `component:${selected}:${signature}` : null, (a) =>
    a.getComponent(selected ?? ""),
  );
  const shap = useApiData(selected ? `shap:${selected}` : null, (a) =>
    a.componentShap(selected ?? ""),
  );

  // ── threat shown in the panel ─────────────────────────────────────────────────────────────────
  const threat: Threat | undefined = useMemo(() => {
    if (!component) return undefined;
    const fromUrl = component.threats.find((t) => t.threat_id === threatParam);
    if (fromUrl) return fromUrl;
    const hot = threatFor(component.id, risk[component.id]?.top_attack_type);
    return hot ?? component.threats.find((t) => t.simulated) ?? component.threats[0];
  }, [component, threatParam, risk]);

  // ── zoom level, exploded view, camera ─────────────────────────────────────────────────────────────
  // L0/L1 are chosen by the user (buttons, or scrolling in and out); L2 is "a component is selected".
  const [baseLevel, setBaseLevel] = useState<0 | 1>(selected ? 1 : 0);
  const level: ZoomLevel = selected ? 2 : baseLevel;
  const [explode, setExplode] = useState(0);
  const [manual, setManual] = useState<CameraRequest>({ preset: OVERVIEW, key: "overview:0" });
  const focus = useMemo<CameraRequest | null>(() => {
    const preset = selected ? focusPreset(selected, explode) : undefined;
    return preset ? { preset, key: `${selected}:${explode}` } : null;
  }, [selected, explode]);
  const camera = focus ?? manual;
  const [tab, setTab] = useState<Tab>(threatParam ? "demo" : "overview");

  const zoomTo = useCallback(
    (next: 0 | 1) => {
      if (selected) setSelection(null);
      setBaseLevel(next);
      setManual({ preset: next === 0 ? OVERVIEW : XRAY, key: `${next}:${performance.now()}` });
    },
    [selected, setSelection],
  );

  const select = useCallback((id: string) => setSelection(id), [setSelection]);

  // Esc zooms out one level (focus → X-ray → overview), except while typing.
  // An effect event always sees the latest level, even if a key arrives before the listener would re-register.
  const onEscape = useEffectEvent((e: KeyboardEvent) => {
    if (e.key !== "Escape") return;
    const el = e.target as HTMLElement | null;
    if (el && ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName)) return;
    if (level === 2) zoomTo(1);
    else if (level === 1) zoomTo(0);
  });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => onEscape(e);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // ── demo (admin + DEMO_MODE) ─────────────────────────────────────────────────────────────────────
  const scenarios = useApiData(isAdmin ? "demo:scenarios" : null, (a) =>
    a.listDemoScenarios().catch((e: unknown) => {
      if (e instanceof ApiError && e.status === 404) return null;
      throw e;
    }),
  );
  const demoOn = (scenarios.data ?? null) !== null;
  const run = useApiData(isAdmin && demoOn ? "demo:run" : null, (a) => a.currentDemoRun());
  const running = run.data?.status === "running";
  const reloadRun = run.reload;
  useEffect(() => {
    if (!running) return;
    const h = setInterval(reloadRun, 2_000);
    return () => clearInterval(h);
  }, [running, reloadRun]);

  // ── ghost drone: the newest GPS-tampering alert on the GNSS receiver ─────────────────────────────────
  const gpsAlert =
    selected === "cmp_gnss"
      ? detail.data?.recent_alerts.find((a) => a.attack_type === "gps_tampering")
      : undefined;
  const [ghost, setGhost] = useState(true);

  const mode = render?.mode ?? null;
  const hot = COMPONENTS.filter((c) => (risk[c.id]?.level ?? "none") !== "none");

  return (
    <div className="mx-auto flex max-w-[1440px] flex-col gap-3">
      <p
        className="rounded-md border border-warning/50 bg-warning/10 py-1 text-center font-mono text-xs font-semibold tracking-widest text-warning"
        data-testid="training-banner"
      >
        UNCLASSIFIED // TRAINING SIMULATION
      </p>
      <div className="flex flex-col gap-4 lg:grid lg:h-[calc(100dvh-10rem)] lg:grid-cols-[minmax(0,1fr)_26rem]">
        <section
          aria-labelledby="anatomy-title"
          className="glass relative flex min-h-0 flex-col overflow-hidden"
        >
          <header className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line p-3">
            <h2 id="anatomy-title" className="font-display text-lg font-semibold">
              Drone anatomy
            </h2>
            <span className="text-xs text-ink-muted" data-testid="zoom-level" aria-live="polite">
              {LEVEL_LABEL[level]}
              {component ? `: ${component.name}` : ""}
            </span>
            <div className="ml-auto flex flex-wrap items-center gap-2">
              <button
                type="button"
                className="btn"
                aria-pressed={level === 0}
                onClick={() => zoomTo(0)}
              >
                Overview
              </button>
              <button
                type="button"
                className="btn"
                aria-pressed={level === 1}
                onClick={() => zoomTo(1)}
              >
                X-ray
              </button>
              <label className="flex items-center gap-2 text-xs text-ink-muted">
                Exploded view
                <input
                  type="range"
                  min={0}
                  max={100}
                  step={5}
                  value={Math.round(explode * 100)}
                  onChange={(e) => setExplode(Number(e.target.value) / 100)}
                  className="w-24 accent-[var(--color-normal)]"
                  data-testid="explode"
                />
              </label>
              {gpsAlert ? (
                <button
                  type="button"
                  className="btn"
                  aria-pressed={ghost}
                  onClick={() => setGhost((g) => !g)}
                >
                  Ghost drone
                </button>
              ) : null}
            </div>
          </header>
          <div
            className="relative h-[52vh] min-h-[320px] lg:h-auto lg:min-h-0 lg:flex-1"
            data-testid="anatomy-scene"
            data-render-mode={mode ?? "pending"}
            data-level={level}
          >
            {/* The pins and callouts are mouse targets; this text and the component list below are the
                screen-reader path (a role="img" box may not contain buttons). */}
            <p className="sr-only" data-testid="scene-summary">
              {`Drone with ${COMPONENTS.length} components. ${
                hot.length
                  ? `Under attack: ${hot.map((c) => `${c.name} (${riskText(risk[c.id])})`).join("; ")}.`
                  : "No component has an active alert."
              } The component list below the picture has the same parts.`}
            </p>
            {mode === "3d" ? (
              <AnatomyCanvas
                risk={risk}
                selected={selected}
                level={level}
                explode={explode}
                reduced={reduced}
                camera={camera}
                onSelect={select}
                onZoomLevel={setBaseLevel}
                onReady={() => undefined}
              />
            ) : mode === "2d" ? (
              <div className="flex h-full items-center p-3">
                <Anatomy2D risk={risk} selected={selected} onSelect={select} />
              </div>
            ) : null}
            {gpsAlert && ghost ? (
              <GhostDrone alert={gpsAlert} onClose={() => setGhost(false)} />
            ) : null}
            {mode ? (
              <p className="pointer-events-none absolute bottom-2 left-3 text-[11px] text-ink-subtle">
                {mode === "3d"
                  ? "3D · drag to orbit, scroll in for X-ray, click a part · Esc zooms out"
                  : `2D schematic · ${render?.reason ?? ""}`}
              </p>
            ) : null}
          </div>
          <nav aria-label="Components" className="border-t border-line p-2">
            <ul className="flex flex-wrap gap-1.5" data-testid="component-list">
              {COMPONENTS.map((c) => {
                const r = risk[c.id];
                const isHot = (r?.level ?? "none") !== "none";
                return (
                  <li key={c.id}>
                    <button
                      type="button"
                      aria-pressed={selected === c.id}
                      aria-label={`${c.name}: ${riskText(r)}`}
                      data-component={c.id}
                      data-risk={r?.level ?? "none"}
                      onClick={() => select(c.id)}
                      className={`inline-flex min-h-8 items-center gap-1 rounded-full border px-2.5 text-xs ${
                        selected === c.id
                          ? "border-normal bg-normal/15 text-ink"
                          : isHot
                            ? "border-malicious/60 bg-malicious/10 text-ink"
                            : "border-line text-ink-muted hover:text-ink"
                      }`}
                    >
                      {isHot ? <span aria-hidden="true">⚠</span> : null}
                      {c.name}
                    </button>
                  </li>
                );
              })}
            </ul>
          </nav>
        </section>

        {component ? (
          <ComponentPanel
            component={component}
            detail={detail.data?.component.id === component.id ? detail.data : undefined}
            shap={shap.data?.component_id === component.id ? shap.data : undefined}
            threat={threat}
            tab={tab}
            onTab={setTab}
            onThreat={(id) => setSelection(component.id, id)}
            onClose={() => zoomTo(1)}
            reduced={reduced}
            mock={api.kind === "mock"}
            demo={{
              scenarios: scenarios.data ?? null,
              run: run.data ?? null,
              isAdmin,
              mock: api.kind === "mock",
              onRun: async (scenarioId, reason) => {
                await api.runDemo(scenarioId, reason);
                run.reload();
              },
            }}
          />
        ) : (
          <aside
            className="glass flex flex-col gap-3 overflow-y-auto p-4 text-sm"
            aria-labelledby="anatomy-intro"
          >
            <h2 id="anatomy-intro" className="font-display text-lg font-semibold">
              Pick a component
            </h2>
            <p className="text-ink-muted">
              Each part of the drone lists the MAVLink messages it sends and obeys, the threats
              against it, how Sentinel detects them and how they are mitigated. Scroll in (or press
              X-ray) to see inside.
            </p>
            <ul
              className="flex flex-wrap items-center gap-3 text-xs text-ink-muted"
              aria-label="Legend"
            >
              <li className="inline-flex items-center gap-1.5">
                <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
                  <circle cx="6" cy="6" r="4.5" className="fill-normal" />
                </svg>
                No active alert
              </li>
              <li className="inline-flex items-center gap-1.5">
                <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
                  <path d="M6 1.5l4.8 8.5H1.2z" className="fill-malicious" />
                </svg>
                ⚠ Under attack (glows red)
              </li>
            </ul>
            <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-subtle">
              Under attack now
            </h3>
            {hot.length ? (
              <ul className="flex flex-col gap-1.5" data-testid="hot-components">
                {hot.map((c) => {
                  const r = risk[c.id];
                  return (
                    <li key={c.id}>
                      <button
                        type="button"
                        className="btn w-full justify-between"
                        onClick={() =>
                          setSelection(c.id, threatFor(c.id, r?.top_attack_type)?.threat_id ?? null)
                        }
                      >
                        <span>{c.name}</span>
                        <Badge tone={r?.level === "low" ? "warning" : "malicious"} icon="warning">
                          {r?.top_attack_type ? ATTACK_LABEL[r.top_attack_type] : "alert"}
                        </Badge>
                      </button>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="text-ink-muted">
                {list.data ? "No component has an active alert." : "Loading…"}
              </p>
            )}
          </aside>
        )}
      </div>
    </div>
  );
}
