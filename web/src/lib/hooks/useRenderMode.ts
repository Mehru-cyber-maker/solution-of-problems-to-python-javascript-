"use client";

import {
  decideRenderMode,
  probeGpu,
  readOverride,
  type GpuProbe,
  type RenderDecision,
} from "@/lib/gpu/capability";

import { useClientValue } from "./useClient";

let probe: GpuProbe | null = null;
let cached: { override: string; decision: RenderDecision } | null = null;

/**
 * The GPU is probed once per tab; the decision is recomputed when the `?render=` override changes, so the
 * override also works after a client-side navigation (e.g. the redirect after signing in).
 */
function read(): RenderDecision {
  probe ??= probeGpu();
  const override = readOverride();
  const key = override ?? "";
  if (!cached || cached.override !== key) {
    cached = { override: key, decision: decideRenderMode(probe, override) };
  }
  return cached.decision;
}

/** null on the server and during hydration (neither 3D nor 2D content is rendered there). */
export function useRenderMode(): RenderDecision | null {
  return useClientValue<RenderDecision | null>(read, null);
}
