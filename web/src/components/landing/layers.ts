import type { serviceColours } from "@/design/tokens";

/**
 * The five services as the landing page's drone layers, bottom to top. `node` is the node name in
 * public/models/drone.glb (scripts/build-drone-glb.mjs builds one node per layer; a test checks they match).
 */
export interface Layer {
  node: string;
  service: keyof typeof serviceColours;
  name: string;
  folder: string;
  part: string;
  text: string;
}

export const LAYERS: readonly Layer[] = [
  {
    node: "layer_attacks",
    service: "attacks",
    name: "Attack simulator",
    folder: "attacks/",
    part: "landing gear",
    text: "Eight MAVLink attack types against the local simulation only, each labelled start to end, rate- and time-capped.",
  },
  {
    node: "layer_sensor",
    service: "sensor",
    name: "Inline sensor",
    folder: "sensor/",
    part: "frame, arms and radio",
    text: "A UDP proxy between drones and the ground station: decodes every frame, keeps PCAPs, enforces approved blocks, fails open.",
  },
  {
    node: "layer_ml",
    service: "ml",
    name: "Detection",
    folder: "ml/",
    part: "companion computer",
    text: "Fast-path rules plus XGBoost on 1 s sliding windows, with SHAP values for every alert.",
  },
  {
    node: "layer_backend",
    service: "backend",
    name: "Backend and agent",
    folder: "backend/",
    part: "flight controller",
    text: "FastAPI, TimescaleDB and the Sentinel agent, which investigates each alert and cites the packets it relied on.",
  },
  {
    node: "layer_web",
    service: "web",
    name: "Dashboard",
    folder: "web/",
    part: "canopy",
    text: "This interface: live airspace, alerts, the agent's reasoning, and the admin's approve-or-reject.",
  },
];

/** Vertical gap added between neighbouring layers when the drone is fully exploded (model units). */
export const EXPLODE_GAP = 0.34;

/** Explosion (0..1, smoothstep) and turn (radians) as a function of scroll progress through the stage. */
export function poseAt(progress: number): { explode: number; turn: number } {
  const t = Math.min(1, Math.max(0, (progress - 0.05) / 0.5));
  return { explode: t * t * (3 - 2 * t), turn: progress * Math.PI * 1.5 };
}

/** The layer the text highlights: none while the drone comes apart, then each in turn, bottom to top. */
export function activeLayerAt(progress: number): number {
  if (progress < 0.55) return -1;
  return Math.min(LAYERS.length - 1, Math.floor(((progress - 0.55) / 0.45) * LAYERS.length));
}
