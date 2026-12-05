"use client";

import { useMediaQuery } from "./useMediaQuery";

/** True when the user asked for less motion (CLAUDE.md, NFR-25). The server assumes reduced motion. */
export function useReducedMotion(): boolean {
  return useMediaQuery("(prefers-reduced-motion: reduce)", true);
}
