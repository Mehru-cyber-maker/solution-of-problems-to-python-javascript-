"use client";

import {
  decideRenderMode,
  probeGpu,
  readOverride,
  type RenderDecision,
} from "@/lib/gpu/capability";

import { useClientValue } from "./useClient";

let cached: RenderDecision | null = null;

function read(): RenderDecision {
  cached ??= decideRenderMode(probeGpu(), readOverride());
  return cached;
}

/** null on the server and during hydration (neither 3D nor 2D content is rendered there). */
export function useRenderMode(): RenderDecision | null {
  return useClientValue<RenderDecision | null>(read, null);
}
