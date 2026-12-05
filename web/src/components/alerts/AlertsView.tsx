"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useId, useMemo } from "react";

import { mergeAlerts, toAlert, type AlertFilter } from "@/lib/alerts/view";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useApi, useLive } from "@/lib/data/LiveProvider";
import type { Alert } from "@/lib/data/types";
import { useApiData } from "@/lib/hooks/useApiData";

import { InspectorHost } from "../agent/Inspect";
import { LiveBackendPending } from "../shell/LiveBackendPending";
import { Badge } from "../ui/Badge";
import { Icon } from "../ui/Icon";
import { ATTACK_LABEL, STATUS } from "../ui/labels";
import { AlertDetail } from "./AlertDetail";

const time = (ts: number) => new Date(ts * 1000).toISOString().slice(11, 19);
const STATUSES = Object.keys(STATUS) as Alert["status"][];
const TYPES: readonly Alert["attack_type"][] = (
  Object.keys(ATTACK_LABEL) as Alert["attack_type"][]
).filter((t) => t !== "normal");

function Select<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T | "";
  options: readonly { value: T; label: string }[];
  onChange: (v: T | "") => void;
}) {
  const id = useId();
  return (
    <div className="flex min-w-0 flex-1 flex-col gap-1">
      <label htmlFor={id} className="text-xs text-ink-subtle">
        {label}
      </label>
      <select
        id={id}
        value={value}
        onChange={(e) => onChange(e.target.value as T | "")}
        className="h-10 rounded-control border border-line bg-raised px-2 text-sm text-ink"
      >
        <option value="">All</option>
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    </div>
  );
}

/**
 * Alerts + the Sentinel agent panel (FR-54). The list and its filters live in the URL (`?status=&type=&drone=&id=`),
 * so a link to one alert can be shared; the list merges the backend's alerts with the live feed's.
 */
export function AlertsView() {
  const api = useApi();
  const auth = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const role = auth.session?.user.role ?? "analyst";

  const filter: AlertFilter = useMemo(() => {
    const f: AlertFilter = {};
    const status = params.get("status");
    const type = params.get("type");
    const drone = Number(params.get("drone"));
    if (status && STATUSES.includes(status as Alert["status"]))
      f.status = status as Alert["status"];
    if (type && TYPES.includes(type as Alert["attack_type"]))
      f.attack_type = type as Alert["attack_type"];
    if (Number.isInteger(drone) && drone > 0) f.drone_id = drone;
    return f;
  }, [params]);
  const selected = params.get("id");

  const setParam = (key: string, value: string | null) => {
    const next = new URLSearchParams(params.toString());
    if (value) next.set(key, value);
    else next.delete(key);
    router.replace(`${pathname}?${next.toString()}`, { scroll: false });
  };

  const live = useLive((s) => s.alerts);
  const loaded = useApiData(
    api
      ? `alerts:${filter.status ?? ""}:${filter.attack_type ?? ""}:${filter.drone_id ?? ""}`
      : null,
    (a) => a.listAlerts({ ...filter, limit: 200 }),
  );
  const alerts = useMemo(
    () => mergeAlerts((loaded.data?.items ?? []).map(toAlert), live, filter),
    [loaded.data, live, filter],
  );
  const drones = useMemo(
    () => [...new Set(alerts.map((a) => a.drone_id))].sort((a, b) => a - b),
    [alerts],
  );

  if (!api) return <LiveBackendPending page="Alerts" />;

  return (
    <InspectorHost>
      <div className="mx-auto grid max-w-[1440px] gap-4 lg:h-[calc(100dvh-7.5rem)] lg:grid-cols-[24rem_minmax(0,1fr)]">
        <section
          aria-labelledby="alerts-title"
          className="glass flex min-h-0 flex-col overflow-hidden"
        >
          <header className="flex flex-col gap-3 border-b border-line p-3">
            <div className="flex items-center gap-2">
              <h2 id="alerts-title" className="font-display text-lg font-semibold">
                Alerts
              </h2>
              <span className="tabular text-sm text-ink-muted" data-testid="alert-count">
                {loaded.loading && !loaded.data ? "loading…" : `${alerts.length} shown`}
              </span>
            </div>
            <div className="flex gap-2">
              <Select
                label="Status"
                value={filter.status ?? ""}
                options={STATUSES.map((s) => ({ value: s, label: STATUS[s].label }))}
                onChange={(v) => setParam("status", v || null)}
              />
              <Select
                label="Attack"
                value={filter.attack_type ?? ""}
                options={TYPES.map((t) => ({ value: t, label: ATTACK_LABEL[t] }))}
                onChange={(v) => setParam("type", v || null)}
              />
              <Select
                label="Drone"
                value={filter.drone_id ? String(filter.drone_id) : ""}
                options={drones.map((d) => ({ value: String(d), label: `Drone ${d}` }))}
                onChange={(v) => setParam("drone", v || null)}
              />
            </div>
            {loaded.error ? (
              <p role="alert" className="text-sm text-malicious">
                Alerts could not be loaded: {loaded.error.message}
              </p>
            ) : null}
          </header>
          <ul
            className="max-h-[50vh] min-h-0 flex-1 overflow-y-auto p-2 lg:max-h-none"
            aria-label="Alerts, newest first"
            data-testid="alerts-list"
          >
            {alerts.length === 0 && !loaded.loading ? (
              <li className="p-3 text-sm text-ink-muted">No alerts match these filters.</li>
            ) : null}
            {alerts.map((a) => {
              const s = STATUS[a.status];
              const current = a.alert_id === selected;
              return (
                <li key={a.alert_id}>
                  <button
                    type="button"
                    onClick={() => setParam("id", a.alert_id)}
                    aria-current={current ? "true" : undefined}
                    data-alert-id={a.alert_id}
                    data-status={a.status}
                    className={`flex w-full flex-col gap-1 rounded-control border px-3 py-2 text-left text-sm ${
                      current
                        ? "border-normal/60 bg-normal/10"
                        : "border-transparent hover:bg-glass"
                    }`}
                  >
                    <span className="flex w-full items-center gap-2">
                      <Icon
                        name="warning"
                        width={16}
                        height={16}
                        className="shrink-0 text-malicious"
                      />
                      <span className="flex-1 truncate font-medium">
                        {ATTACK_LABEL[a.attack_type]}
                      </span>
                      <span className="tabular font-mono text-xs text-ink-subtle">
                        {time(a.ts)}
                      </span>
                    </span>
                    <span className="flex w-full flex-wrap items-center gap-2 pl-6 text-xs text-ink-muted">
                      <span>Drone {a.drone_id}</span>
                      <span className="tabular">score {a.score.toFixed(2)}</span>
                      <Badge tone={s.tone} icon={s.icon}>
                        {s.label}
                      </Badge>
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        </section>

        <section aria-label="Alert details" className="glass min-h-0 overflow-y-auto">
          {selected ? (
            <AlertDetail key={selected} api={api} alertId={selected} role={role} />
          ) : (
            <div className="grid h-full min-h-[200px] place-items-center p-6 text-center text-sm text-ink-muted">
              <p>
                Select an alert to see its evidence, the Sentinel agent&apos;s investigation, and
                the actions you can take.
              </p>
            </div>
          )}
        </section>
      </div>
    </InspectorHost>
  );
}
