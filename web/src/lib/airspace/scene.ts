/**
 * Render-side state shared by the 3D scene and the 2D view: smoothed node positions and the curve of every
 * link. Links are quadratic Bézier curves bowed upwards and slightly sideways, so they read as arcs in 3D
 * and still curve in the top-down 2D view. All arrays are allocated when the model grows, never per frame.
 */
import type { AirLink, AirNode, ModelSnapshot } from "./model";
import type { CurveFn } from "./particles";

const SMOOTHING_PER_S = 3;

export class SceneDriver {
  nodes: AirNode[] = [];
  links: AirLink[] = [];
  private index = new Map<string, number>();
  /** Current (smoothed) node positions, xyz per node. */
  private pos = new Float32Array(0);
  private target = new Float32Array(0);
  /** p0, control, p1 per link (9 floats). */
  private ctrl = new Float32Array(0);
  private linkEnds = new Int32Array(0);

  setModel(model: Pick<ModelSnapshot, "nodes" | "links">): void {
    const grew = model.nodes.length !== this.nodes.length;
    if (grew) {
      const pos = new Float32Array(model.nodes.length * 3);
      const index = new Map<string, number>();
      model.nodes.forEach((n, i) => {
        index.set(n.key, i);
        const old = this.index.get(n.key);
        const src = old !== undefined ? this.pos.subarray(old * 3, old * 3 + 3) : n.pos;
        pos[i * 3] = src[0] ?? 0;
        pos[i * 3 + 1] = src[1] ?? 0;
        pos[i * 3 + 2] = src[2] ?? 0;
      });
      this.pos = pos;
      this.index = index;
      this.target = new Float32Array(model.nodes.length * 3);
    }
    model.nodes.forEach((n, i) => {
      this.target[i * 3] = n.pos[0];
      this.target[i * 3 + 1] = n.pos[1];
      this.target[i * 3 + 2] = n.pos[2];
    });
    this.nodes = model.nodes;
    if (model.links.length !== this.links.length) {
      this.ctrl = new Float32Array(model.links.length * 9);
      this.linkEnds = new Int32Array(model.links.length * 2);
    }
    model.links.forEach((l, i) => {
      this.linkEnds[i * 2] = this.index.get(l.from) ?? 0;
      this.linkEnds[i * 2 + 1] = this.index.get(l.to) ?? 0;
    });
    this.links = model.links;
    this.updateCurves();
  }

  /** Moves nodes towards their targets (frame-rate independent); `instant` jumps (reduced motion). */
  tick(dtMs: number, instant = false): void {
    const k = instant ? 1 : 1 - Math.exp((-SMOOTHING_PER_S * Math.min(dtMs, 250)) / 1000);
    for (let i = 0; i < this.pos.length; i++) {
      const p = this.pos[i] ?? 0;
      this.pos[i] = p + ((this.target[i] ?? 0) - p) * k;
    }
    this.updateCurves();
  }

  nodePosition(i: number, out: Float32Array | number[], o = 0): void {
    out[o] = this.pos[i * 3] ?? 0;
    out[o + 1] = this.pos[i * 3 + 1] ?? 0;
    out[o + 2] = this.pos[i * 3 + 2] ?? 0;
  }

  /** Point on link `link` at t ∈ [0, 1]; the particle engine's CurveFn. */
  readonly curve: CurveFn = (link, t, out, o) => {
    const c = link * 9;
    const u = 1 - t;
    const a = u * u;
    const b = 2 * u * t;
    const d = t * t;
    const q = this.ctrl;
    out[o] = a * (q[c] ?? 0) + b * (q[c + 3] ?? 0) + d * (q[c + 6] ?? 0);
    out[o + 1] = a * (q[c + 1] ?? 0) + b * (q[c + 4] ?? 0) + d * (q[c + 7] ?? 0);
    out[o + 2] = a * (q[c + 2] ?? 0) + b * (q[c + 5] ?? 0) + d * (q[c + 8] ?? 0);
  };

  private updateCurves(): void {
    const p = this.pos;
    for (let l = 0; l < this.links.length; l++) {
      const i = (this.linkEnds[l * 2] ?? 0) * 3;
      const j = (this.linkEnds[l * 2 + 1] ?? 0) * 3;
      const x0 = p[i] ?? 0;
      const y0 = p[i + 1] ?? 0;
      const z0 = p[i + 2] ?? 0;
      const x1 = p[j] ?? 0;
      const y1 = p[j + 1] ?? 0;
      const z1 = p[j + 2] ?? 0;
      const dx = x1 - x0;
      const dz = z1 - z0;
      const len = Math.hypot(dx, dz) || 1;
      // Bow: up by a quarter of the length, sideways by a tenth (perpendicular in the ground plane).
      const side = 0.1 * len;
      const q = l * 9;
      this.ctrl[q] = x0;
      this.ctrl[q + 1] = y0;
      this.ctrl[q + 2] = z0;
      this.ctrl[q + 3] = (x0 + x1) / 2 + (-dz / len) * side;
      this.ctrl[q + 4] = (y0 + y1) / 2 + 0.25 * len;
      this.ctrl[q + 5] = (z0 + z1) / 2 + (dx / len) * side;
      this.ctrl[q + 6] = x1;
      this.ctrl[q + 7] = y1;
      this.ctrl[q + 8] = z1;
    }
  }
}
