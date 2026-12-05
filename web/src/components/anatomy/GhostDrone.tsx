"use client";

import { evidenceEndpoints, ghostTrack, type GhostTrack } from "@/lib/anatomy/ghost";
import { collectPages } from "@/lib/api/pages";
import type { AlertOut } from "@/lib/api/sentinel";
import { useApiData } from "@/lib/hooks/useApiData";

/** Seconds of GPS fixes before and after the alert that the figure covers. */
const BEFORE_S = 8;
const AFTER_S = 4;
/** The API's largest page, and a bound on the fixes drawn: a dense recording is paged, not cut silently (U-2). */
const PAGE = 500;
const MAX_FIXES = 5_000;
const W = 320;
const H = 200;
const PAD = 18;

/**
 * Ghost drone (docs/drone-anatomy.md §7) for a GPS-tampering alert: the reported path (red, with crosses on the
 * injected fixes) against the inertial estimate (cyan): the drone's own fixes, and dead reckoning from its last
 * one at each injected fix's time. Built from the alert's evidence and the recorded messages.
 */
export function GhostDrone({ alert, onClose }: { alert: AlertOut; onClose: () => void }) {
  const track = useApiData(`ghost:${alert.alert_id}`, async (api) => {
    const [evidence, fixes] = await Promise.all([
      api.alertEvidence(alert.alert_id),
      collectPages(
        (cursor) =>
          api.listMessages({
            drone_id: alert.drone_id,
            msg_type: "GLOBAL_POSITION_INT",
            since: alert.ts - BEFORE_S,
            until: alert.ts + AFTER_S,
            limit: PAGE,
            ...(cursor ? { cursor } : {}),
          }),
        MAX_FIXES,
      ),
    ]);
    return { ...ghostTrack(fixes.items, evidenceEndpoints(evidence)), truncated: fixes.truncated };
  });
  return (
    <figure
      className="absolute right-2 top-2 z-30 w-[min(340px,calc(100%-1rem))] rounded-2xl border border-line bg-sunken/95 p-2.5 shadow-lg"
      data-testid="ghost-drone"
    >
      <div className="flex items-start gap-2">
        <figcaption className="flex-1 text-xs">
          <span className="font-semibold">Ghost drone</span> · drone {alert.drone_id}, alert at{" "}
          {new Date(alert.ts * 1000).toISOString().slice(11, 19)} UTC
        </figcaption>
        <button
          type="button"
          className="btn-ghost -mr-1 -mt-1 h-8 w-8"
          onClick={onClose}
          aria-label="Hide the ghost drone"
        >
          ✕
        </button>
      </div>
      {track.data ? (
        <Plot track={track.data} />
      ) : (
        <p className="py-6 text-center text-xs text-ink-muted">
          {track.error ? `Could not load the fixes: ${track.error.message}` : "Loading fixes…"}
        </p>
      )}
    </figure>
  );
}

function Plot({ track }: { track: GhostTrack & { truncated: boolean } }) {
  const all = [...track.reported, ...track.estimate];
  if (all.length < 2) {
    return (
      <p className="py-6 text-center text-xs text-ink-muted">
        Not enough GPS fixes around this alert.
      </p>
    );
  }
  const xs = all.map((p) => p.x);
  const ys = all.map((p) => p.y);
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const span = Math.max(x1 - x0, y1 - y0, 1);
  const k = Math.min((W - 2 * PAD) / span, (H - 2 * PAD) / span);
  const sx = (x: number) => PAD + (x - x0) * k + (W - 2 * PAD - (x1 - x0) * k) / 2;
  const sy = (y: number) => H - PAD - (y - y0) * k - (H - 2 * PAD - (y1 - y0) * k) / 2;
  const path = (pts: { x: number; y: number }[]) =>
    pts.map((p) => `${sx(p.x)},${sy(p.y)}`).join(" ");
  const scaleM = niceMetres(span / 3);
  const genuine = track.reported.filter((p) => !p.injected);
  const injected = track.reported.filter((p) => p.injected);
  const predicted = new Map(track.estimate.map((p) => [p.msgId, p]));
  return (
    <>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="mt-1 w-full"
        role="img"
        aria-labelledby="ghost-summary"
      >
        {injected.map((p) => {
          const e = predicted.get(p.msgId);
          return e ? (
            <line
              key={`gap-${p.msgId}`}
              x1={sx(p.x)}
              y1={sy(p.y)}
              x2={sx(e.x)}
              y2={sy(e.y)}
              strokeWidth={0.75}
              strokeDasharray="2 3"
              className="stroke-ink-subtle"
            />
          ) : null;
        })}
        <polyline points={path(genuine)} fill="none" strokeWidth={2} className="stroke-normal" />
        {genuine.map((p) => (
          <circle key={p.msgId} cx={sx(p.x)} cy={sy(p.y)} r={2.2} className="fill-normal" />
        ))}
        {injected.map((p) => {
          const e = predicted.get(p.msgId);
          return e ? (
            <circle
              key={`est-${p.msgId}`}
              cx={sx(e.x)}
              cy={sy(e.y)}
              r={3.5}
              fill="none"
              strokeWidth={1.5}
              className="stroke-normal"
            />
          ) : null;
        })}
        <polyline
          points={path(injected)}
          fill="none"
          strokeWidth={1.5}
          className="stroke-malicious"
        />
        {injected.map((p) => (
          <path
            key={p.msgId}
            d={`M${sx(p.x) - 4} ${sy(p.y) - 4}l8 8m0 -8l-8 8`}
            strokeWidth={2}
            className="stroke-malicious"
          />
        ))}
        <line
          x1={PAD}
          y1={H - 6}
          x2={PAD + scaleM * k}
          y2={H - 6}
          strokeWidth={1.5}
          className="stroke-ink-subtle"
        />
        <text x={PAD + scaleM * k + 4} y={H - 3} className="fill-ink-muted" fontSize={10}>
          {scaleM} m
        </text>
      </svg>
      <ul className="mt-1 flex flex-col gap-0.5 text-[11px] text-ink-muted" aria-label="Legend">
        <li>
          <span className="text-malicious">✕—✕</span> injected fixes the ground station was told
          (the ghost)
        </li>
        <li>
          <span className="text-normal">●—●</span> the drone&apos;s own fixes ·{" "}
          <span className="text-normal">○</span> its dead-reckoned position at each injected fix
        </li>
      </ul>
      <p id="ghost-summary" className="mt-1 text-xs" data-testid="ghost-summary">
        {track.injectedCount} injected fix{track.injectedCount === 1 ? "" : "es"} among{" "}
        {track.reported.length} reported;{" "}
        {track.maxGapM === null
          ? "no genuine fix to compare against."
          : `largest gap to the inertial estimate ${Math.round(track.maxGapM)} m.`}
      </p>
      {track.truncated ? (
        <p className="mt-1 text-xs text-warning" role="status" data-testid="ghost-truncated">
          ⚠ Only the first {MAX_FIXES.toLocaleString("en")} fixes of this window are drawn; the
          recording has more.
        </p>
      ) : null}
    </>
  );
}

/** 1, 2 or 5 × 10^n metres, at most `max`. */
function niceMetres(max: number): number {
  const p = 10 ** Math.floor(Math.log10(Math.max(max, 1)));
  return [5, 2, 1].map((m) => m * p).find((v) => v <= max) ?? p;
}
