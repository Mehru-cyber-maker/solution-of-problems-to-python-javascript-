"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useId, useMemo, useState } from "react";

import { toAlert } from "@/lib/alerts/view";
import { ApiError, MAX_LIMIT, type SentinelApi } from "@/lib/api/sentinel";
import { useApi } from "@/lib/data/LiveProvider";
import type { AgentStep, MessageEnvelope } from "@/lib/data/types";
import { ReplayClock, SPEEDS, density, type Speed } from "@/lib/forensics/replay";
import { useApiData } from "@/lib/hooks/useApiData";

import { AgentTimeline } from "../agent/AgentTimeline";
import { InspectorHost } from "../agent/Inspect";
import { AirspaceView } from "../airspace/AirspaceView";
import { Icon } from "../ui/Icon";
import { ATTACK_LABEL } from "../ui/labels";
import { ReplayScope } from "./ReplayScope";

/** Most messages one replay loads (about 5 minutes of a three-drone flight at the mock's rate). */
const MAX_MESSAGES = 60_000;
const LENGTHS = [30, 60, 120, 300] as const;
const BINS = 120;
/** Investigations replayed per window: the newest alerts' runs. */
const MAX_RUNS = 20;

const hms = (ms: number) => new Date(ms).toISOString().slice(11, 19);

interface Window {
  start: number;
  end: number;
}

async function loadWindow(api: SentinelApi, requested: Window) {
  // A window that reaches into the future ends now.
  const w = { start: requested.start, end: Math.min(requested.end, Date.now()) };
  const messages: MessageEnvelope[] = [];
  let cursor: string | undefined;
  do {
    const page = await api.listMessages({
      since: w.start / 1000,
      until: w.end / 1000,
      limit: MAX_LIMIT,
      ...(cursor ? { cursor } : {}),
    });
    messages.push(...page.items);
    cursor = page.next_cursor ?? undefined;
  } while (cursor && messages.length < MAX_MESSAGES);
  const alerts = await api.listAlerts({ since: w.start / 1000, until: w.end / 1000, limit: 500 });
  // The investigations those alerts started, with the steps taken inside the window.
  const runs = await Promise.all(
    alerts.items
      .slice(0, MAX_RUNS)
      .map((a) => api.listRuns({ alert_id: a.alert_id, mode: "investigation", limit: 5 })),
  );
  const stepLists = await Promise.all(
    runs.flatMap((page) => page.items).map((r) => api.runSteps(r.run_id)),
  );
  const steps: AgentStep[] = stepLists
    .flat()
    .filter((st) => st.ts * 1000 >= w.start && st.ts * 1000 <= w.end)
    .sort((a, b) => a.ts - b.ts || a.seq - b.seq);
  return {
    window: w,
    // The API returns newest first; the replay needs time order.
    messages: messages.reverse(),
    alerts: alerts.items.map(toAlert).sort((a, b) => a.ts - b.ts),
    steps,
    truncated: cursor !== undefined,
  };
}

/**
 * Forensics (FR-55): pick a window (around an alert, or the last minutes), scrub through it, and replay it in the
 * 3D airspace at 0.5×–8× with the alerts marked on the timeline. The URL carries the alert or window, so a
 * replay can be linked from a report.
 */
export function ForensicsView() {
  const api = useApi();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const ids = useId();
  const [length, setLength] = useState<(typeof LENGTHS)[number]>(60);

  const recent = useApiData("forensics:alerts", (a) => a.listAlerts({ limit: 50 }));
  const alertId = params.get("alert");
  const fromParam = Number(params.get("from"));
  const win: Window | null = useMemo(() => {
    const span = length * 1000;
    if (Number.isFinite(fromParam) && fromParam > 0) {
      return { start: fromParam * 1000, end: fromParam * 1000 + span };
    }
    const items = recent.data?.items ?? [];
    const a = (alertId ? items.find((x) => x.alert_id === alertId) : undefined) ?? items[0];
    if (!a) return null;
    // A third of the window before the alert, so the attack's first packets are in view.
    return { start: a.ts * 1000 - span / 3, end: a.ts * 1000 + (2 * span) / 3 };
  }, [alertId, fromParam, recent.data, length]);

  const key = win ? `${Math.round(win.start)}:${Math.round(win.end)}` : null;
  const data = useApiData(key, (a) =>
    win ? loadWindow(a, win) : Promise.reject(new Error("no window")),
  );
  // The window as loaded (its end clamped to now), which the clock, scrubber and density strip use.
  const loaded = data.data?.window ?? null;
  const clock = useMemo(
    () => (loaded && data.data ? new ReplayClock(loaded.start, loaded.end) : null),
    [data.data, loaded],
  );
  const [gen, setGen] = useState(0);
  const [pos, setPos] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState<Speed>(1);
  const [scrub, setScrub] = useState<number | null>(null);

  useEffect(() => {
    if (!clock) return;
    const h = setInterval(() => {
      setPos(clock.position());
      setPlaying(clock.playing);
    }, 200);
    return () => clearInterval(h);
  }, [clock]);

  const bins = useMemo(
    () => (loaded && data.data ? density(data.data.messages, loaded.start, loaded.end, BINS) : []),
    [data.data, loaded],
  );
  const peak = Math.max(1, ...bins);

  const choose = (value: string) => {
    const next = new URLSearchParams();
    if (value === "latest") next.set("from", String(Math.floor(Date.now() / 1000 - length)));
    else next.set("alert", value);
    router.replace(`${pathname}?${next.toString()}`, { scroll: false });
  };
  const seek = (ms: number) => {
    if (!clock) return;
    clock.seek(ms);
    setPos(clock.position());
    setScrub(null);
    setGen((g) => g + 1);
  };
  const toggle = () => {
    if (!clock) return;
    if (clock.playing) clock.pause();
    else {
      const before = clock.position();
      clock.play();
      // At the end, play starts over: rebuild the replayed model from the start, as after a seek.
      if (clock.position() < before) setGen((g) => g + 1);
    }
    setPlaying(clock.playing);
    setPos(clock.position());
  };
  const changeSpeed = (s: Speed) => {
    clock?.setSpeed(s);
    setSpeed(s);
  };

  const alerts = data.data?.alerts ?? [];
  const shown = loaded ? Math.min(loaded.end, Math.max(loaded.start, scrub ?? pos)) : 0;
  // The investigation steps taken up to the replay position, by run.
  const runsSoFar = [
    ...(data.data?.steps ?? [])
      .filter((st) => st.ts * 1000 <= shown)
      .reduce(
        (m, st) => m.set(st.run_id, [...(m.get(st.run_id) ?? []), st]),
        new Map<string, AgentStep[]>(),
      ),
  ];
  const pct = (ms: number) =>
    loaded ? ((ms - loaded.start) / (loaded.end - loaded.start)) * 100 : 0;
  const selectValue =
    alertId ??
    (Number.isFinite(fromParam) && fromParam > 0
      ? "latest"
      : (recent.data?.items[0]?.alert_id ?? ""));

  return (
    <div className="mx-auto flex max-w-[1440px] flex-col gap-4">
      <section aria-labelledby="forensics-title" className="glass flex flex-col gap-4 p-4">
        <div className="flex flex-wrap items-end gap-3">
          <h2 id="forensics-title" className="mr-auto font-display text-lg font-semibold">
            Forensics replay
          </h2>
          <div className="flex min-w-[16rem] flex-col gap-1">
            <label htmlFor={`${ids}-window`} className="text-xs text-ink-subtle">
              Window
            </label>
            <select
              id={`${ids}-window`}
              value={selectValue}
              onChange={(e) => choose(e.target.value)}
              className="h-10 rounded-control border border-line bg-raised px-2 text-sm text-ink"
            >
              <option value="latest">
                The last {length < 60 ? `${length} s` : `${length / 60} min`}
              </option>
              {(recent.data?.items ?? []).map((a) => (
                <option key={a.alert_id} value={a.alert_id}>
                  Around {ATTACK_LABEL[a.attack_type].toLowerCase()} on drone {a.drone_id} ·{" "}
                  {hms(a.ts * 1000)}
                </option>
              ))}
            </select>
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor={`${ids}-length`} className="text-xs text-ink-subtle">
              Length
            </label>
            <select
              id={`${ids}-length`}
              value={length}
              onChange={(e) => setLength(Number(e.target.value) as (typeof LENGTHS)[number])}
              className="h-10 rounded-control border border-line bg-raised px-2 text-sm text-ink"
            >
              {LENGTHS.map((l) => (
                <option key={l} value={l}>
                  {l < 60 ? `${l} s` : `${l / 60} min`}
                </option>
              ))}
            </select>
          </div>
        </div>

        {data.error ? (
          <p role="alert" className="text-sm text-malicious">
            The window could not be loaded:{" "}
            {data.error instanceof ApiError ? data.error.detail : data.error.message}
          </p>
        ) : null}

        {loaded && clock && data.data && !data.loading ? (
          <div className="flex flex-col gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                className="btn font-medium"
                onClick={toggle}
                data-testid="replay-play"
                aria-pressed={playing}
              >
                <Icon name={playing ? "pause" : "play"} width={16} height={16} />
                {playing ? "Pause" : "Play"}
              </button>
              <button type="button" className="btn" onClick={() => seek(pos - 5_000)}>
                Back 5 s
              </button>
              <button type="button" className="btn" onClick={() => seek(pos + 5_000)}>
                Forward 5 s
              </button>
              <div role="group" aria-label="Replay speed" className="flex gap-1">
                {SPEEDS.map((s) => (
                  <button
                    key={s}
                    type="button"
                    className="btn px-2.5"
                    aria-pressed={speed === s}
                    onClick={() => changeSpeed(s)}
                  >
                    {s}×
                  </button>
                ))}
              </div>
              <span
                className="tabular ml-auto font-mono text-sm"
                data-testid="replay-time"
                aria-live="off"
              >
                {hms(shown)} UTC
              </span>
            </div>

            <div className="relative pt-7">
              <div
                className="pointer-events-none absolute inset-x-0 top-7 flex h-8 items-end gap-px"
                aria-hidden="true"
              >
                {bins.map((n, i) => (
                  <span
                    key={i}
                    className="flex-1 rounded-t-sm bg-normal/25"
                    style={{ height: `${(n / peak) * 100}%` }}
                  />
                ))}
              </div>
              {alerts.map((a) => (
                <button
                  key={a.alert_id}
                  type="button"
                  onClick={() => seek(a.ts * 1000 - 3_000)}
                  className="absolute top-0 -translate-x-1/2 text-malicious hover:scale-110"
                  style={{ left: `${pct(a.ts * 1000)}%` }}
                  aria-label={`Jump to the ${ATTACK_LABEL[a.attack_type].toLowerCase()} alert at ${hms(a.ts * 1000)}`}
                  data-testid="alert-marker"
                >
                  <Icon name="warning" width={18} height={18} />
                </button>
              ))}
              <label htmlFor={`${ids}-scrub`} className="sr-only">
                Replay position
              </label>
              <input
                id={`${ids}-scrub`}
                type="range"
                min={loaded.start}
                max={loaded.end}
                step={100}
                value={shown}
                aria-valuetext={`${hms(shown)} UTC`}
                onChange={(e) => setScrub(Number(e.target.value))}
                onPointerUp={(e) => seek(Number(e.currentTarget.value))}
                onKeyUp={(e) => seek(Number(e.currentTarget.value))}
                className="relative h-8 w-full accent-normal"
                data-testid="replay-scrubber"
              />
              <div className="flex justify-between font-mono text-[11px] text-ink-subtle">
                <span>{hms(loaded.start)}</span>
                <span>
                  {data.data.messages.length.toLocaleString("en-GB")} messages · {alerts.length}{" "}
                  alert(s)
                  {data.data.truncated ? " · window truncated" : ""}
                </span>
                <span>{hms(loaded.end)}</span>
              </div>
            </div>
            <PcapList api={api} />
          </div>
        ) : !data.error ? (
          <p className="text-sm text-ink-muted" role="status">
            {loaded
              ? "Loading the window's messages…"
              : recent.loading
                ? "Loading alerts…"
                : "Nothing recorded yet."}
          </p>
        ) : null}
      </section>

      {loaded && clock && data.data && !data.loading ? (
        <ReplayScope
          key={`${key}:${gen}`}
          messages={data.data.messages}
          alerts={data.data.alerts}
          steps={data.data.steps}
          clock={clock}
        >
          <AirspaceView title="Replay" paused={!playing} className="lg:h-[72vh]" />
        </ReplayScope>
      ) : null}

      {data.data && !data.loading ? (
        <InspectorHost>
          <section
            aria-labelledby="replay-steps-title"
            className="glass flex flex-col gap-3 p-4"
            data-testid="replay-steps"
          >
            <h2 id="replay-steps-title" className="font-display text-lg font-semibold">
              Sentinel at this point
            </h2>
            {runsSoFar.length === 0 ? (
              <p className="text-sm text-ink-muted">
                No investigation step yet at {hms(shown)} UTC
                {data.data.steps.length > 0
                  ? `; ${data.data.steps.length} step(s) later in this window.`
                  : "."}
              </p>
            ) : (
              runsSoFar.map(([runId, steps]) => (
                <AgentTimeline
                  key={runId}
                  steps={steps}
                  label={`Investigation ${runId.slice(0, 8)} up to ${hms(shown)} UTC`}
                />
              ))
            )}
          </section>
        </InspectorHost>
      ) : null}
    </div>
  );
}

function PcapList({ api }: { api: SentinelApi }) {
  const pcaps = useApiData("pcaps", (a) => a.listPcaps());
  const [error, setError] = useState<string | null>(null);
  if (api.kind === "mock") {
    return (
      <p className="text-xs text-ink-subtle" data-testid="pcap-note">
        <Icon name="layers" width={14} height={14} className="mr-1 inline" />
        PCAP: the mock data source records no packet captures. With the sensor running, its rolling
        PCAPs are listed here and download through short-lived links.
      </p>
    );
  }
  return (
    <div className="text-sm">
      <h3 className="text-xs font-medium uppercase tracking-wide text-ink-subtle">
        Packet captures
      </h3>
      {pcaps.error ? (
        <p className="text-ink-muted" data-testid="pcap-error">
          Captures could not be listed: {pcaps.error.message}
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="text-malicious">
          {error}
        </p>
      ) : null}
      <ul className="mt-1 flex flex-wrap gap-2" data-testid="pcap-list">
        {(pcaps.data ?? []).map((p) => (
          <li key={p.object_name}>
            <button
              type="button"
              className="btn"
              onClick={() =>
                void api.pcapUrl(p.object_name).then(
                  (u) => window.location.assign(u.url),
                  (e: unknown) => setError(e instanceof Error ? e.message : "download failed"),
                )
              }
            >
              <Icon name="arrow" width={16} height={16} /> {p.object_name} (
              {Math.round(p.size / 1024)} KiB)
            </button>
          </li>
        ))}
        {pcaps.data?.length === 0 ? <li className="text-ink-muted">No captures stored.</li> : null}
      </ul>
    </div>
  );
}
