"use client";

import { COMPONENTS, type ComponentRisk } from "@/lib/anatomy/model";
import { SCHEMATIC, project, schematicCallouts, type Vec3 } from "@/lib/anatomy/scene";

const CALLOUTS = schematicCallouts();
const NAME = Object.fromEntries(COMPONENTS.map((c) => [c.id, c.name]));
const CORNERS: Vec3[] = [
  [0.5, 0.05, 0.5],
  [-0.5, 0.05, 0.5],
  [-0.5, 0.05, -0.5],
  [0.5, 0.05, -0.5],
];
const pt = (p: Vec3) => project(p);

/**
 * 2D fallback (docs/drone-anatomy.md §7): an oblique SVG schematic of the drone with the same hotspots as the 3D
 * view, laid out as callouts so none overlap. Like the 3D pins, the callouts are for the mouse; the component
 * list under the scene is the keyboard and screen-reader path.
 */
export function Anatomy2D({
  risk,
  selected,
  onSelect,
}: {
  risk: Record<string, ComponentRisk>;
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const { width: W, height: H } = SCHEMATIC;
  const centre = pt([0, 0.05, 0]);
  const mastBottom = pt([0, 0.06, -0.22]);
  const mastTop = pt([0, 0.46, -0.22]);
  return (
    <div
      className="relative mx-auto aspect-[560/320] w-full max-w-[820px]"
      data-testid="anatomy-2d"
    >
      <svg viewBox={`0 0 ${W} ${H}`} className="absolute inset-0 h-full w-full" aria-hidden="true">
        <g className="stroke-ink-subtle" strokeWidth={2} fill="none">
          {CORNERS.map((c, i) => {
            const p = pt(c);
            return (
              <g key={i}>
                <line x1={centre.x} y1={centre.y} x2={p.x} y2={p.y} strokeWidth={5} />
                <ellipse cx={p.x} cy={p.y - 12} rx={40} ry={11} strokeDasharray="4 4" />
              </g>
            );
          })}
          <ellipse cx={centre.x} cy={centre.y} rx={55} ry={24} className="fill-sunken" />
          <line x1={mastBottom.x} y1={mastBottom.y} x2={mastTop.x} y2={mastTop.y} />
        </g>
        {CALLOUTS.map((c) => {
          const hot = (risk[c.id]?.level ?? "none") !== "none";
          const active = selected === c.id;
          const tx = c.side === "left" ? c.label.x + 150 : c.label.x - 150;
          return (
            <g key={c.id}>
              <polyline
                points={`${c.anchor.x},${c.anchor.y} ${tx},${c.label.y} ${c.label.x},${c.label.y}`}
                fill="none"
                strokeWidth={active ? 1.6 : 1}
                className={hot ? "stroke-malicious" : active ? "stroke-normal" : "stroke-line"}
              />
              {hot ? (
                <path
                  d={`M${c.anchor.x} ${c.anchor.y - 6}l6 10.5h-12z`}
                  className="fill-malicious"
                />
              ) : (
                <circle cx={c.anchor.x} cy={c.anchor.y} r={4} className="fill-normal" />
              )}
            </g>
          );
        })}
      </svg>
      {CALLOUTS.map((c) => {
        const hot = (risk[c.id]?.level ?? "none") !== "none";
        return (
          <button
            key={c.id}
            type="button"
            tabIndex={-1}
            aria-hidden="true"
            data-component={c.id}
            onClick={() => onSelect(c.id)}
            style={{
              left: `${(c.label.x / W) * 100}%`,
              top: `${(c.label.y / H) * 100}%`,
            }}
            className={`absolute flex max-w-[27%] -translate-y-1/2 items-center gap-1 truncate rounded-full border px-2 py-0.5 text-[11px] ${
              c.side === "right" ? "-translate-x-full" : ""
            } ${
              hot
                ? "border-malicious/70 bg-malicious/15 text-ink"
                : selected === c.id
                  ? "border-normal bg-normal/20 text-ink"
                  : "border-line bg-sunken/80 text-ink-muted"
            }`}
          >
            {hot ? <span aria-hidden="true">⚠</span> : null}
            <span className="truncate">{NAME[c.id]}</span>
          </button>
        );
      })}
    </div>
  );
}
