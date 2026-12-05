/**
 * The "ghost drone" for GPS tampering (docs/drone-anatomy.md §7): the path the ground station was told
 * (every GLOBAL_POSITION_INT fix, injected ones included) against where the drone's own fixes and velocities say
 * it was (dead reckoning from its last genuine fix). Every figure comes from the messages; nothing is assumed
 * beyond a flat-earth projection, which is accurate to well under a metre over a few hundred metres.
 */
import type { WsMessage } from "@/lib/api/sentinel";

const M_PER_DEG = 111_320;

export interface TrackPoint {
  /** Metres east and north of the first fix. */
  x: number;
  y: number;
  ts: number;
  msgId: string;
}

export interface GhostTrack {
  /** Every fix the ground station received, in time order; `injected` fixes came from a suspect endpoint. */
  reported: (TrackPoint & { injected: boolean })[];
  /** The drone's genuine fixes plus, at each injected fix's time, where dead reckoning puts the drone. */
  estimate: TrackPoint[];
  /** Largest distance between an injected fix and the estimate at the same time (metres); null if none. */
  maxGapM: number | null;
  injectedCount: number;
}

const endpoint = (m: WsMessage["msg"]) => `${m.src_ip}:${m.src_port}`;
const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : null);

/**
 * @param messages GLOBAL_POSITION_INT messages of one drone (any order; other types are ignored)
 * @param suspects `ip:port` endpoints the alert's evidence came from
 */
export function ghostTrack(
  messages: readonly WsMessage[],
  suspects: ReadonlySet<string>,
): GhostTrack {
  const fixes = messages
    .filter((m) => m.msg.msg_type === "GLOBAL_POSITION_INT")
    .map((m) => ({
      m,
      lat: num(m.msg.payload.lat),
      lon: num(m.msg.payload.lon),
      vx: num(m.msg.payload.vx) ?? 0,
      vy: num(m.msg.payload.vy) ?? 0,
    }))
    .filter((f): f is typeof f & { lat: number; lon: number } => f.lat !== null && f.lon !== null)
    .sort((a, b) => a.m.msg.ts - b.m.msg.ts || (a.m.id < b.m.id ? -1 : 1));
  const first = fixes[0];
  if (!first) return { reported: [], estimate: [], maxGapM: null, injectedCount: 0 };
  const cosLat = Math.cos(((first.lat / 1e7) * Math.PI) / 180);
  const xy = (lat: number, lon: number) => ({
    x: ((lon - first.lon) / 1e7) * M_PER_DEG * cosLat,
    y: ((lat - first.lat) / 1e7) * M_PER_DEG,
  });

  const reported: GhostTrack["reported"] = [];
  const estimate: TrackPoint[] = [];
  let last: { x: number; y: number; ts: number; ve: number; vn: number } | null = null;
  let maxGap: number | null = null;
  let injectedCount = 0;
  for (const f of fixes) {
    const p = { ...xy(f.lat, f.lon), ts: f.m.msg.ts, msgId: f.m.id };
    const injected = suspects.has(endpoint(f.m.msg));
    reported.push({ ...p, injected });
    if (!injected) {
      // vx is north and vy east, in cm/s.
      last = { x: p.x, y: p.y, ts: p.ts, vn: f.vx / 100, ve: f.vy / 100 };
      estimate.push(p);
      continue;
    }
    injectedCount++;
    if (!last) continue;
    const dt = p.ts - last.ts;
    const at = { x: last.x + last.ve * dt, y: last.y + last.vn * dt, ts: p.ts, msgId: f.m.id };
    estimate.push(at);
    const gap = Math.hypot(p.x - at.x, p.y - at.y);
    maxGap = maxGap === null ? gap : Math.max(maxGap, gap);
  }
  return { reported, estimate, maxGapM: maxGap, injectedCount };
}

/** Endpoints (`ip:port`) the evidence messages were sent from. */
export function evidenceEndpoints(evidence: readonly WsMessage[]): Set<string> {
  return new Set(evidence.map((m) => endpoint(m.msg)));
}
