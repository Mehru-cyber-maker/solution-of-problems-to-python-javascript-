/** A tiny registry the FPS overlay reads: a 3D canvas registers its renderer stats here while mounted. */
export interface RendererStats {
  calls: number;
  triangles: number;
  geometries: number;
  textures: number;
}

let source: (() => RendererStats) | null = null;

export function registerRendererStats(fn: () => RendererStats): () => void {
  source = fn;
  return () => {
    if (source === fn) source = null;
  };
}

export function readRendererStats(): RendererStats | null {
  return source ? source() : null;
}

/** Frame-time summary over a window of frame durations (ms). */
export function frameSummary(durations: readonly number[]): { fps: number; p95Ms: number } {
  if (durations.length === 0) return { fps: 0, p95Ms: 0 };
  const total = durations.reduce((a, b) => a + b, 0);
  const sorted = [...durations].sort((a, b) => a - b);
  const p95 = sorted[Math.min(sorted.length - 1, Math.ceil(sorted.length * 0.95) - 1)] ?? 0;
  return { fps: (1000 * durations.length) / total, p95Ms: p95 };
}

/**
 * Main-thread timings of the airspace's own work (feed batches, particle step, buffer upload), kept in
 * fixed rings so recording allocates nothing. They do not depend on the GPU, which makes them the part of
 * the frame budget CI can check (ADR-0012).
 */
const RING = 512;
const rings = new Map<string, { buf: Float64Array; n: number }>();

export function recordTiming(name: string, ms: number): void {
  let r = rings.get(name);
  if (!r) {
    r = { buf: new Float64Array(RING), n: 0 };
    rings.set(name, r);
  }
  r.buf[r.n % RING] = ms;
  r.n++;
}

export interface TimingSummary {
  n: number;
  p50: number;
  p95: number;
  max: number;
}

export function timingSummary(name: string): TimingSummary | null {
  const r = rings.get(name);
  if (!r || r.n === 0) return null;
  const vals = Array.from(r.buf.subarray(0, Math.min(r.n, RING))).sort((a, b) => a - b);
  const q = (p: number) => vals[Math.min(vals.length - 1, Math.floor(p * vals.length))] ?? 0;
  return { n: r.n, p50: q(0.5), p95: q(0.95), max: vals[vals.length - 1] ?? 0 };
}

export function resetTimings(): void {
  rings.clear();
}
