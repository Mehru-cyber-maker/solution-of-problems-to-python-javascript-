/**
 * The airspace model: who is talking to whom, where the drones are, and which link each message travels on.
 * It runs inside the Web Worker (or on the main thread when workers are unavailable) and is pure, so it is
 * unit-tested without a browser.
 *
 * Roles come from the proxy's own addressing (sensor/proxy.py), not from guesses about sys IDs:
 * - drone→GCS messages are forwarded to the GCS endpoint, so their `dst_port` is the GCS port; a GCS→drone
 *   message whose `src_port` is that port came from the ground station;
 * - GCS→drone messages are forwarded to the drone's endpoint, so their `dst_port` is the drone's port; a
 *   drone→GCS message from that port on the drone's link came from the drone itself.
 * Any other sender (an injector, a replayer, a spoofer using a real sys ID from another port) is a separate
 * "sender" node next to the drone whose link carried it.
 */
import type { AttackType } from "@/lib/contracts/types";
import type { Alert, MavMessage, MessageEnvelope } from "@/lib/data/types";

import { Flags, senderKey, type FlagSnapshot, type SenderKey } from "./flags";

export type Vec3 = [number, number, number];
export type NodeRole = "gcs" | "drone" | "sender";

export interface AirNode {
  key: string;
  role: NodeRole;
  label: string;
  /** Drone ID for drones; the drone whose link a sender used, for senders. */
  droneId: number | null;
  /** `ip:port/sys_id` of a sender node; null for the GCS and drones. */
  endpoint: SenderKey | null;
  /** Scene position (x east, y up, z south), in scene units. */
  pos: Vec3;
  /** Drones: a GLOBAL_POSITION_INT fix has placed it (otherwise it waits on a ring). */
  hasFix: boolean;
  flagged: boolean;
  attackTypes: AttackType[];
  /** Model clock (ms) of the last message from or to this node. */
  lastSeenMs: number;
}

export interface AirLink {
  key: string;
  /** Node keys. Packets travel from → to, or to → from when the route says "reverse". */
  from: string;
  to: string;
  /** Messages per second over the last second. */
  rate: number;
  /** Carries messages of a flagged sender. */
  flagged: boolean;
}

export interface ModelSnapshot {
  nodes: AirNode[];
  links: AirLink[];
  flags: FlagSnapshot;
  /** Scene units per metre of the current layout. */
  scale: number;
}

/** Per message of a batch, in order: the link it travels on and its bits. */
export interface RouteBatch {
  link: Int32Array;
  bits: Uint8Array;
}

export const ROUTE_REVERSE = 1;
export const ROUTE_MALICIOUS = 2;

export const GCS_KEY = "gcs";
const droneKey = (id: number) => `drone:${id}`;
const senderNodeKey = (s: SenderKey) => `sender:${s}`;

/** Horizontal radius (scene units) the drones are fitted into. */
export const SCENE_RADIUS = 6;
/** Drones without a fix wait on this ring; senders sit outside the drones. */
const WAIT_RING = 3.5;
const SENDER_RING_MIN = 8.5;
const BASE_ALTITUDE = 0.8;
const MIN_FIT_METRES = 60;
const RATE_WINDOW_MS = 1_000;

const METRES_PER_DEG_LAT = 110_540;
const METRES_PER_DEG_LON_EQ = 111_320;

interface Fix {
  lat: number;
  lon: number;
  altM: number;
}

interface DroneState {
  id: number;
  port: number | null;
  firstFix: Fix | null;
  fix: Fix | null;
  lastSeenMs: number;
}

interface SenderState {
  key: SenderKey;
  droneId: number;
  order: number;
  lastSeenMs: number;
}

interface LinkState {
  link: AirLink;
  index: number;
  /** Message counts per 100 ms bucket over the last second. */
  buckets: { at: number; n: number }[];
}

function readFix(msg: MavMessage): Fix | null {
  if (msg.msg_type !== "GLOBAL_POSITION_INT") return null;
  const p = msg.payload as Record<string, unknown>;
  const lat = p["lat"];
  const lon = p["lon"];
  const rel = p["relative_alt"];
  if (typeof lat !== "number" || typeof lon !== "number") return null;
  if (lat === 0 && lon === 0) return null;
  return {
    lat: lat / 1e7,
    lon: lon / 1e7,
    altM: typeof rel === "number" ? rel / 1000 : 0,
  };
}

/** East/north metres of `fix` from `origin` (flat-earth: fine over a few kilometres). */
export function enuMetres(origin: Pick<Fix, "lat" | "lon">, fix: Pick<Fix, "lat" | "lon">) {
  const east =
    (fix.lon - origin.lon) * METRES_PER_DEG_LON_EQ * Math.cos((origin.lat * Math.PI) / 180);
  const north = (fix.lat - origin.lat) * METRES_PER_DEG_LAT;
  return { east, north };
}

export class AirspaceModel {
  readonly flags = new Flags();
  private gcsPort: number | null = null;
  private readonly drones = new Map<number, DroneState>();
  private readonly senders = new Map<SenderKey, SenderState>();
  private readonly links = new Map<string, LinkState>();
  private readonly linkOrder: LinkState[] = [];
  private gcsLastSeen = 0;
  /** Largest horizontal distance (m) of any drone from the origin so far: the fit only zooms out. */
  private fitMetres = MIN_FIT_METRES;
  private dirty = true;
  private lastFlagVersion = -1;

  /**
   * Routes the messages of one batch and applies its alerts. Alerts are applied after the messages, so an
   * alert can resolve evidence that arrived in the same batch.
   */
  ingest(
    messages: readonly MessageEnvelope[],
    alerts: readonly Alert[],
    nowMs: number,
  ): RouteBatch {
    const link = new Int32Array(messages.length);
    const bits = new Uint8Array(messages.length);
    messages.forEach((env, i) => {
      const r = this.route(env, nowMs);
      link[i] = r.link;
      bits[i] = r.bits;
    });
    let flagsChanged = false;
    for (const a of alerts) flagsChanged = this.flags.apply(a) || flagsChanged;
    if (flagsChanged) {
      this.dirty = true;
      // Packets of this batch from a sender flagged just now are malicious too.
      messages.forEach((env, i) => {
        if (this.flags.isMalicious(env.id, senderKey(env.msg)))
          bits[i] = (bits[i] ?? 0) | ROUTE_MALICIOUS;
      });
    }
    return { link, bits };
  }

  /** The current layout; null when nothing changed since the last call (positions, links, flags, rates). */
  snapshot(nowMs: number, force = false): ModelSnapshot | null {
    const rates = this.updateRates(nowMs);
    const flags = this.flags.snapshot();
    if (!force && !this.dirty && !rates && flags.version === this.lastFlagVersion) return null;
    this.dirty = false;
    this.lastFlagVersion = flags.version;
    const nodes = this.layout(); // also refreshes each link's `flagged`
    return {
      nodes,
      links: this.linkOrder.map((l) => ({ ...l.link })),
      flags,
      scale: SCENE_RADIUS / this.fitMetres,
    };
  }

  private route(env: MessageEnvelope, nowMs: number): { link: number; bits: number } {
    const msg = env.msg;
    const sender = senderKey(msg);
    this.flags.note(env.id, sender);
    const drone = this.drone(msg.drone_id, nowMs);
    let bits = this.flags.isMalicious(env.id, sender) ? ROUTE_MALICIOUS : 0;

    if (msg.direction === "drone_to_gcs") {
      if (this.gcsPort === null) this.gcsPort = msg.dst_port;
      const home = drone.port !== null ? msg.src_port === drone.port : msg.sys_id === drone.id;
      if (home) {
        const fix = readFix(msg);
        if (fix) this.place(drone, fix);
        this.gcsLastSeen = nowMs;
        return { link: this.link(GCS_KEY, droneKey(drone.id), nowMs), bits: bits | ROUTE_REVERSE };
      }
      // Someone else talking to the ground station on this drone's link (spoofed telemetry).
      const s = this.sender(sender, drone.id, nowMs);
      return { link: this.link(senderNodeKey(s.key), GCS_KEY, nowMs), bits };
    }

    if (msg.direction === "gcs_to_drone") {
      if (drone.port === null || drone.port !== msg.dst_port) {
        drone.port = msg.dst_port;
        this.dirty = true;
      }
      if (this.gcsPort !== null && msg.src_port === this.gcsPort) {
        this.gcsLastSeen = nowMs;
        return { link: this.link(GCS_KEY, droneKey(drone.id), nowMs), bits };
      }
    }
    // A command (or unknown direction) from anyone but the GCS: its own node, pointed at the drone.
    bits &= ~ROUTE_REVERSE;
    const s = this.sender(sender, drone.id, nowMs);
    return { link: this.link(senderNodeKey(s.key), droneKey(drone.id), nowMs), bits };
  }

  private drone(id: number, nowMs: number): DroneState {
    let d = this.drones.get(id);
    if (!d) {
      d = { id, port: null, firstFix: null, fix: null, lastSeenMs: nowMs };
      this.drones.set(id, d);
      this.dirty = true;
    }
    d.lastSeenMs = nowMs;
    return d;
  }

  private sender(key: SenderKey, droneId: number, nowMs: number): SenderState {
    let s = this.senders.get(key);
    if (!s) {
      s = { key, droneId, order: this.senders.size, lastSeenMs: nowMs };
      this.senders.set(key, s);
      this.dirty = true;
    }
    s.lastSeenMs = nowMs;
    return s;
  }

  private link(from: string, to: string, nowMs: number): number {
    const key = `${from}~${to}`;
    let l = this.links.get(key);
    if (!l) {
      l = {
        link: { key, from, to, rate: 0, flagged: false },
        index: this.linkOrder.length,
        buckets: [],
      };
      this.links.set(key, l);
      this.linkOrder.push(l);
      this.dirty = true;
    }
    const at = Math.floor(nowMs / 100) * 100;
    const last = l.buckets[l.buckets.length - 1];
    if (last && last.at === at) last.n += 1;
    else l.buckets.push({ at, n: 1 });
    return l.index;
  }

  private place(drone: DroneState, fix: Fix): void {
    drone.firstFix ??= fix;
    drone.fix = fix;
    this.dirty = true;
  }

  /** Recomputes link rates; true when any rounded rate changed. */
  private updateRates(nowMs: number): boolean {
    let changed = false;
    for (const l of this.linkOrder) {
      while (l.buckets.length > 0 && (l.buckets[0]?.at ?? 0) <= nowMs - RATE_WINDOW_MS)
        l.buckets.shift();
      const rate = l.buckets.reduce((s, b) => s + b.n, 0) * (1000 / RATE_WINDOW_MS);
      if (Math.round(rate) !== Math.round(l.link.rate)) changed = true;
      l.link.rate = rate;
    }
    return changed;
  }

  /** Origin: the mean of each drone's first fix (the ground station is assumed to sit among its drones). */
  private origin(): Fix | null {
    const firsts = [...this.drones.values()].flatMap((d) => (d.firstFix ? [d.firstFix] : []));
    if (firsts.length === 0) return null;
    const n = firsts.length;
    return {
      lat: firsts.reduce((s, f) => s + f.lat, 0) / n,
      lon: firsts.reduce((s, f) => s + f.lon, 0) / n,
      altM: 0,
    };
  }

  private layout(): AirNode[] {
    const nodes: AirNode[] = [];
    const flags = this.flags;
    nodes.push({
      key: GCS_KEY,
      role: "gcs",
      label: "Ground station",
      droneId: null,
      endpoint: null,
      pos: [0, 0, 0],
      hasFix: true,
      flagged: false,
      attackTypes: [],
      lastSeenMs: this.gcsLastSeen,
    });

    const origin = this.origin();
    const metres = new Map<number, { east: number; north: number; up: number }>();
    if (origin) {
      for (const d of this.drones.values()) {
        if (!d.fix) continue;
        const { east, north } = enuMetres(origin, d.fix);
        metres.set(d.id, { east, north, up: d.fix.altM });
        this.fitMetres = Math.max(this.fitMetres, Math.hypot(east, north) * 1.15);
      }
    }
    const scale = SCENE_RADIUS / this.fitMetres;
    const drones = [...this.drones.values()].sort((a, b) => a.id - b.id);
    const angleOf = new Map<number, number>();
    drones.forEach((d, i) => {
      const m = metres.get(d.id);
      let pos: Vec3;
      if (m) {
        pos = [m.east * scale, BASE_ALTITUDE + Math.max(0, m.up) * scale * 2, -m.north * scale];
      } else {
        const a = (i / Math.max(1, drones.length)) * Math.PI * 2;
        pos = [Math.cos(a) * WAIT_RING, BASE_ALTITUDE, Math.sin(a) * WAIT_RING];
      }
      const h = Math.hypot(pos[0], pos[2]);
      angleOf.set(
        d.id,
        h > 0.3 ? Math.atan2(pos[2], pos[0]) : (i / Math.max(1, drones.length)) * Math.PI * 2,
      );
      nodes.push({
        key: droneKey(d.id),
        role: "drone",
        label: `Drone ${d.id}`,
        droneId: d.id,
        endpoint: null,
        pos,
        hasFix: m !== undefined,
        flagged: false,
        attackTypes: [],
        lastSeenMs: d.lastSeenMs,
      });
    });

    const perDrone = new Map<number, number>();
    const ring = Math.max(SENDER_RING_MIN, SCENE_RADIUS * 1.35);
    for (const s of [...this.senders.values()].sort((a, b) => a.order - b.order)) {
      const k = perDrone.get(s.droneId) ?? 0;
      perDrone.set(s.droneId, k + 1);
      const a =
        (angleOf.get(s.droneId) ?? 0) + (k % 2 === 0 ? 1 : -1) * (0.22 + 0.2 * Math.floor(k / 2));
      const flagged = flags.isFlaggedSender(s.key);
      nodes.push({
        key: senderNodeKey(s.key),
        role: "sender",
        label: `Sender ${s.key}`,
        droneId: s.droneId,
        endpoint: s.key,
        pos: [Math.cos(a) * ring, 0.45, Math.sin(a) * ring],
        hasFix: false,
        flagged,
        attackTypes: flags.attackTypesOf(s.key),
        lastSeenMs: s.lastSeenMs,
      });
    }

    for (const l of this.linkOrder) {
      l.link.flagged =
        l.link.from.startsWith("sender:") &&
        flags.isFlaggedSender(l.link.from.slice("sender:".length));
    }
    return nodes;
  }
}
