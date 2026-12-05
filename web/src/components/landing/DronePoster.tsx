import { serviceColours, surface } from "@/design/tokens";

import { LAYERS } from "./layers";
import { markerPath } from "./Marker";

/**
 * The drone as five isometric plates: the poster shown while the 3D scene loads, and the 2D fallback (FR-57).
 * The CSS variable --explode (0 = assembled, 1 = exploded) spreads the plates; the stage sets it on scroll.
 */
const W = 520;
const H = 520;
const CX = 230;
const BASE_Y = 330;

function plate(cx: number, cy: number, half: number, depth: number) {
  const dx = half;
  const dy = half * 0.5;
  const top = `M${cx} ${cy - dy} L${cx + dx} ${cy} L${cx} ${cy + dy} L${cx - dx} ${cy} Z`;
  const side = `M${cx - dx} ${cy} L${cx} ${cy + dy} L${cx + dx} ${cy} L${cx + dx} ${cy + depth} L${cx} ${cy + dy + depth} L${cx - dx} ${cy + depth} Z`;
  return { top, side };
}

const SIZES = [150, 175, 105, 95, 115];
const DEPTH = [10, 14, 22, 8, 30];

export function DronePoster({ labelled = true }: { labelled?: boolean }) {
  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      className="h-full w-full"
      role="img"
      aria-label="The drone taken apart into five layers, one per service: attack simulator, inline sensor, detection, backend and agent, dashboard."
    >
      <defs>
        <radialGradient id="poster-glow" cx="50%" cy="55%" r="55%">
          <stop offset="0%" stopColor="#22d3ee" stopOpacity="0.16" />
          <stop offset="100%" stopColor={surface.bg} stopOpacity="0" />
        </radialGradient>
      </defs>
      <ellipse cx={CX} cy={BASE_Y + 120} rx="210" ry="46" fill="url(#poster-glow)" />
      {LAYERS.map((layer, i) => {
        const colour = serviceColours[layer.service];
        const { top, side } = plate(CX, 0, SIZES[i] ?? 100, DEPTH[i] ?? 10);
        const y = BASE_Y - i * 26;
        return (
          <g
            key={layer.node}
            style={{
              transform: `translateY(calc(${y}px - var(--explode, 1) * ${i * 44}px))`,
              transition: "transform 120ms linear",
            }}
          >
            <path d={side} fill={colour} opacity="0.35" />
            <path d={top} fill={surface.raised} stroke={colour} strokeWidth="2" />
            <path d={top} fill={colour} opacity="0.16" />
            {labelled ? (
              <g style={{ opacity: "var(--explode, 1)" }}>
                <path
                  d={`M${CX + (SIZES[i] ?? 100)} 0 H${CX + 200}`}
                  stroke={colour}
                  strokeOpacity="0.6"
                  strokeDasharray="3 4"
                />
                <path
                  d={markerPath(layer.service)}
                  fill={colour}
                  transform={`translate(${CX + 204} -8)`}
                />
                <text x={CX + 226} y="5" fill="#e6edf8" fontSize="15" fontFamily="var(--font-mono)">
                  {layer.folder}
                </text>
              </g>
            ) : null}
          </g>
        );
      })}
    </svg>
  );
}
