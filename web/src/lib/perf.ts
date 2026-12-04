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
