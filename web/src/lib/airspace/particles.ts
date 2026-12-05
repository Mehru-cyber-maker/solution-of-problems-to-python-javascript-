/**
 * Packet particles (FR-53): a fixed pool of `capacity` slots, allocated once and reused. Nothing is allocated
 * per frame: `step` writes positions into pre-allocated arrays that the renderers copy into their instance
 * buffers. Above the cap, packets are sampled (the UI shows the rate); malicious packets have their own share
 * of the budget, so a flood of normal traffic never hides an attack.
 */
import type { MessageEnvelope } from "@/lib/data/types";

import { ROUTE_MALICIOUS, ROUTE_REVERSE } from "./model";

/** Each class has its own shape, so colour is never the only signal (CLAUDE.md "3D UI rules"). */
export const PARTICLE_SHAPE = {
  normal: { mesh: "sphere", glyph: "circle" },
  malicious: { mesh: "octahedron", glyph: "triangle" },
} as const;

export type ParticleClass = keyof typeof PARTICLE_SHAPE;

/** Time a packet takes to cross its link. */
export const PARTICLE_LIFE_MS = 1_600;
/** Share of the particle budget reserved for malicious packets when both kinds exceed it. */
export const MALICIOUS_SHARE = 0.25;
/** Aim below the cap so bursts between rate updates do not overwrite live particles. */
const FILL = 0.9;
const RATE_BUCKET_MS = 100;
const RATE_BUCKETS = 10;

/** Evaluates link `link` at parameter t in [0, 1] and writes x, y, z into out[o..o+2]. */
export type CurveFn = (link: number, t: number, out: Float32Array, o: number) => void;

/**
 * Keeps a fraction p of the packets offered, with p = budget / incoming rate (capped at 1). An accumulator
 * rather than a random draw: exactly 1 in 1/p packets is kept, which makes the shown rate true and the tests
 * deterministic.
 */
export class Sampler {
  private readonly counts = new Float64Array(RATE_BUCKETS);
  private bucketAt = 0;
  private acc = 0;
  /** Current keep probability. */
  p = 1;

  /** Packets per second offered over the last second (complete buckets only; the current one is filling). */
  rate(now: number): number {
    this.advance(now);
    const current = Math.floor(this.bucketAt / RATE_BUCKET_MS) % RATE_BUCKETS;
    let n = 0;
    for (let i = 0; i < RATE_BUCKETS; i++) if (i !== current) n += this.counts[i] ?? 0;
    return n * (1000 / ((RATE_BUCKETS - 1) * RATE_BUCKET_MS));
  }

  count(now: number): void {
    this.advance(now);
    const i = Math.floor(this.bucketAt / RATE_BUCKET_MS) % RATE_BUCKETS;
    this.counts[i] = (this.counts[i] ?? 0) + 1;
  }

  /** Offers one packet; true when it is kept. */
  keep(): boolean {
    if (this.p >= 1) return true;
    this.acc += this.p;
    if (this.acc >= 1) {
      this.acc -= 1;
      return true;
    }
    return false;
  }

  private advance(now: number): void {
    const at = Math.floor(now / RATE_BUCKET_MS) * RATE_BUCKET_MS;
    if (this.bucketAt === 0) {
      this.bucketAt = at;
      return;
    }
    const steps = Math.min(RATE_BUCKETS, Math.max(0, (at - this.bucketAt) / RATE_BUCKET_MS));
    for (let k = 1; k <= steps; k++) {
      this.counts[
        Math.floor((this.bucketAt + k * RATE_BUCKET_MS) / RATE_BUCKET_MS) % RATE_BUCKETS
      ] = 0;
    }
    if (at > this.bucketAt) this.bucketAt = at;
  }
}

export interface SamplingInfo {
  /** Fraction of packets drawn, per class (1 = all). */
  normal: number;
  malicious: number;
  /** Packets offered per second, per class. */
  normalRate: number;
  maliciousRate: number;
  /** Particles on screen now. */
  live: number;
  capacity: number;
}

const ALIVE = 4;

export class ParticleField {
  readonly capacity: number;
  readonly lifeMs: number;
  private readonly born: Float64Array;
  private readonly link: Int32Array;
  private readonly bits: Uint8Array;
  /** The message each slot carries (references to objects that already exist; nothing is copied). */
  private readonly refs: (MessageEnvelope | null)[];
  private next = 0;
  private readonly normalSampler = new Sampler();
  private readonly badSampler = new Sampler();

  /** Positions written by `step`, compacted per class, and the slot behind each instance. */
  readonly normalPos: Float32Array;
  readonly badPos: Float32Array;
  readonly normalSlot: Int32Array;
  readonly badSlot: Int32Array;
  normalCount = 0;
  badCount = 0;

  constructor(capacity: number, lifeMs = PARTICLE_LIFE_MS) {
    this.capacity = capacity;
    this.lifeMs = lifeMs;
    this.born = new Float64Array(capacity);
    this.link = new Int32Array(capacity);
    this.bits = new Uint8Array(capacity);
    this.refs = new Array<MessageEnvelope | null>(capacity).fill(null);
    this.normalPos = new Float32Array(capacity * 3);
    this.badPos = new Float32Array(capacity * 3);
    this.normalSlot = new Int32Array(capacity);
    this.badSlot = new Int32Array(capacity);
  }

  /**
   * Offers one packet that starts at `at` (ms, may be in the near future to spread a batch out). Returns true
   * when it got a slot. The ring overwrites the oldest slot, so the pool never exceeds its capacity.
   */
  spawn(env: MessageEnvelope, link: number, routeBits: number, at: number): boolean {
    const bad = (routeBits & ROUTE_MALICIOUS) !== 0;
    const sampler = bad ? this.badSampler : this.normalSampler;
    sampler.count(at);
    if (!sampler.keep()) return false;
    const i = this.next;
    this.next = (i + 1) % this.capacity;
    this.born[i] = at;
    this.link[i] = link;
    this.bits[i] = (routeBits & (ROUTE_MALICIOUS | ROUTE_REVERSE)) | ALIVE;
    this.refs[i] = env;
    return true;
  }

  /** Recomputes the keep probabilities from the incoming rates. Call every ~100 ms. */
  retune(now: number): void {
    const budget = (this.capacity * FILL * 1000) / this.lifeMs; // packets per second the pool can show
    const badRate = this.badSampler.rate(now);
    const normalRate = this.normalSampler.rate(now);
    const badBudget = Math.max(budget * MALICIOUS_SHARE, budget - normalRate);
    const badShown = Math.min(badRate, badBudget);
    this.badSampler.p = badRate <= badBudget ? 1 : badBudget / badRate;
    const normalBudget = Math.max(0, budget - badShown);
    this.normalSampler.p = normalRate <= normalBudget ? 1 : normalBudget / normalRate;
  }

  sampling(now: number): SamplingInfo {
    return {
      normal: this.normalSampler.p,
      malicious: this.badSampler.p,
      normalRate: this.normalSampler.rate(now),
      maliciousRate: this.badSampler.rate(now),
      live: this.normalCount + this.badCount,
      capacity: this.capacity,
    };
  }

  /** Marks packets already in flight as malicious (an alert arrived after them). Returns how many changed. */
  recolor(isMalicious: (env: MessageEnvelope) => boolean): number {
    let changed = 0;
    for (let i = 0; i < this.capacity; i++) {
      const b = this.bits[i] ?? 0;
      const env = this.refs[i];
      if ((b & ALIVE) === 0 || !env || (b & ROUTE_MALICIOUS) !== 0) continue;
      if (isMalicious(env)) {
        this.bits[i] = b | ROUTE_MALICIOUS;
        changed++;
      }
    }
    return changed;
  }

  /** Writes the positions of all live particles at time `now`; expired slots are released. */
  step(now: number, curve: CurveFn): void {
    let n = 0;
    let m = 0;
    for (let i = 0; i < this.capacity; i++) {
      const b = this.bits[i] ?? 0;
      if ((b & ALIVE) === 0) continue;
      const age = now - (this.born[i] ?? 0);
      if (age >= this.lifeMs) {
        this.bits[i] = 0;
        this.refs[i] = null;
        continue;
      }
      if (age < 0) continue; // scheduled for later in this batch
      let t = age / this.lifeMs;
      if ((b & ROUTE_REVERSE) !== 0) t = 1 - t;
      if ((b & ROUTE_MALICIOUS) !== 0) {
        curve(this.link[i] ?? 0, t, this.badPos, m * 3);
        this.badSlot[m++] = i;
      } else {
        curve(this.link[i] ?? 0, t, this.normalPos, n * 3);
        this.normalSlot[n++] = i;
      }
    }
    this.normalCount = n;
    this.badCount = m;
  }

  /** The message of the n-th drawn instance of a class (picking). */
  messageAt(cls: ParticleClass, index: number): MessageEnvelope | null {
    const slots = cls === "malicious" ? this.badSlot : this.normalSlot;
    const count = cls === "malicious" ? this.badCount : this.normalCount;
    if (index < 0 || index >= count) return null;
    return this.refs[slots[index] ?? -1] ?? null;
  }

  clear(): void {
    this.bits.fill(0);
    this.refs.fill(null);
    this.normalCount = 0;
    this.badCount = 0;
  }
}

/** "1 in 3" style text for a keep probability. */
export function samplingLabel(p: number): string {
  if (p >= 0.999) return "all packets";
  const n = 1 / Math.max(p, 1e-6);
  return `1 in ${n < 10 ? n.toFixed(1) : Math.round(n).toLocaleString("en-GB")}`;
}
