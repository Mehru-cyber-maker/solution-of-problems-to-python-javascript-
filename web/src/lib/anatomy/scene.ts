/**
 * Drone Anatomy scene rules (docs/drone-anatomy.md §7), kept free of three.js so they can be unit-tested:
 * zoom levels with hysteresis, the exploded view, the overview and X-ray camera presets, and the MAVLink
 * data-flow path drawn at L1.
 */
import { COMPONENTS, getComponent } from "./model";

export type Vec3 = readonly [number, number, number];
/** L0 overview, L1 X-ray, L2 focus on one component. */
export type ZoomLevel = 0 | 1 | 2;

export interface CameraPreset {
  position: Vec3;
  target: Vec3;
}

/** Centre the parts explode away from (between the two frame plates). */
export const CENTRE: Vec3 = [0, 0.05, 0];
export const OVERVIEW: CameraPreset = { position: [1.55, 0.95, 1.65], target: CENTRE };
export const XRAY: CameraPreset = { position: [0.95, 0.62, 1.0], target: CENTRE };
/** Zooming closer than this enters X-ray; zooming back out past LEAVE_XRAY returns to the overview. */
export const ENTER_XRAY = 1.85;
export const LEAVE_XRAY = 2.05;
/** How far (scene units) a part moves at a full explode. */
export const EXPLODE_DISTANCE = 0.32;
/** Shell opacity per level (L1/L2 show the internals, §7: "~15% opacity"). */
export const SHELL_OPACITY: Record<ZoomLevel, number> = { 0: 1, 1: 0.15, 2: 0.15 };
/** Opacity of the parts that are not selected at L2 (dimmed). */
export const DIMMED_OPACITY = 0.22;
/** Telemetry path drawn at L1: GNSS → flight controller → telemetry radio → ground station. */
export const FLOW_PATH: readonly string[] = ["cmp_gnss", "cmp_fc", "cmp_telemetry"];
/** Where the ground station sits off-model, for the last segment of the flow line. */
export const GCS_POINT: Vec3 = [-1.05, 0.35, -0.75];

export function distance(a: Vec3, b: Vec3): number {
  return Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
}

/** The zoom level after the camera moved to `cameraDistance` from its target (only L0 ↔ L1; L2 is a click). */
export function zoomLevelFor(current: ZoomLevel, cameraDistance: number): ZoomLevel {
  if (current === 0 && cameraDistance < ENTER_XRAY) return 1;
  if (current === 1 && cameraDistance > LEAVE_XRAY) return 0;
  return current;
}

/** Where a component sits at `amount` (0..1) of the exploded view: pushed out along its direction from CENTRE. */
export function explodedPosition(base: Vec3, amount: number): Vec3 {
  const d: Vec3 = [base[0] - CENTRE[0], base[1] - CENTRE[1], base[2] - CENTRE[2]];
  const len = Math.hypot(...d);
  const [dx, dy, dz] = len < 0.02 ? [0, 1, 0] : [d[0] / len, d[1] / len, d[2] / len];
  const k = Math.max(0, Math.min(1, amount)) * EXPLODE_DISTANCE;
  return [base[0] + dx * k, base[1] + dy * k, base[2] + dz * k];
}

/** The camera preset for a component, shifted with the part when the view is exploded. */
export function focusPreset(componentId: string, explode: number): CameraPreset | undefined {
  const c = getComponent(componentId);
  if (!c) return undefined;
  const target = c.camera.target as unknown as Vec3;
  const moved = explodedPosition(target, explode);
  const shift = [0, 1, 2].map((i) => moved[i]! - target[i]!) as unknown as Vec3;
  const position = c.camera.position as unknown as Vec3;
  return {
    position: [position[0] + shift[0], position[1] + shift[1], position[2] + shift[2]],
    target: moved,
  };
}

/** The data-flow polyline at `explode`: each part on the path, then the ground station. */
export function flowPoints(explode: number): Vec3[] {
  const pts = FLOW_PATH.map((id) => {
    const c = getComponent(id);
    return c ? explodedPosition(c.camera.target as unknown as Vec3, explode) : null;
  }).filter((p): p is Vec3 => p !== null);
  return [...pts, GCS_POINT];
}

// ── 2D fallback (§7: "SVG schematic with the same hotspots and panel") ──────────────────────────────────
export const SCHEMATIC = { width: 560, height: 320, scale: 185, cx: 280, cy: 160 } as const;

/** Oblique projection of a model point onto the schematic (x right, y up, z towards the viewer). */
export function project([x, y, z]: Vec3): { x: number; y: number } {
  const s = SCHEMATIC;
  return { x: s.cx + (x + z * 0.35) * s.scale, y: s.cy + (-y + z * 0.25) * s.scale };
}

export interface Callout {
  id: string;
  anchor: { x: number; y: number };
  label: { x: number; y: number };
  side: "left" | "right";
}

/**
 * Callouts for the schematic: parts left of the median go to a left column, the rest to a right one, each
 * column sorted by height and evenly spaced, so hotspots never overlap however close the parts are.
 */
export function schematicCallouts(): Callout[] {
  const anchors = COMPONENTS.map((c) => ({
    id: c.id,
    anchor: project(c.camera.target as unknown as Vec3),
  }));
  const byX = [...anchors].sort((a, b) => a.anchor.x - b.anchor.x || (a.id < b.id ? -1 : 1));
  const half = Math.ceil(byX.length / 2);
  const columns: [Callout["side"], typeof anchors][] = [
    ["left", byX.slice(0, half)],
    ["right", byX.slice(half)],
  ];
  const out: Callout[] = [];
  for (const [side, items] of columns) {
    items.sort((a, b) => a.anchor.y - b.anchor.y || (a.id < b.id ? -1 : 1));
    const step = (SCHEMATIC.height - 44) / Math.max(1, items.length - 1);
    items.forEach((a, i) => {
      out.push({
        ...a,
        side,
        label: { x: side === "left" ? 8 : SCHEMATIC.width - 8, y: 22 + i * step },
      });
    });
  }
  return out;
}
