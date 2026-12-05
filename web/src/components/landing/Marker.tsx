import { serviceColours } from "@/design/tokens";

import type { Layer } from "./layers";

/** Each service has its own shape as well as its colour, so layers never rely on colour alone. */
const SHAPES: Record<Layer["service"], string> = {
  attacks: "M8 1.5L15 14.5H1z",
  sensor: "M8 8m-6.5 0a6.5 6.5 0 1 0 13 0a6.5 6.5 0 1 0-13 0",
  ml: "M8 1L15 8L8 15L1 8z",
  backend: "M2 2h12v12H2z",
  web: "M8 1l6 3.5v7L8 15l-6-3.5v-7z",
};

export function Marker({ service, size = 14 }: { service: Layer["service"]; size?: number }) {
  return (
    <svg viewBox="0 0 16 16" width={size} height={size} aria-hidden="true" className="shrink-0">
      <path d={SHAPES[service]} fill={serviceColours[service]} />
    </svg>
  );
}

export function markerPath(service: Layer["service"]): string {
  return SHAPES[service];
}
