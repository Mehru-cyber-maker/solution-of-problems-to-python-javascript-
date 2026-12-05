import { readFileSync, statSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import headline from "@/content/headline.json";

import { LAYERS, activeLayerAt, poseAt } from "./layers";

const GLB = join(__dirname, "..", "..", "..", "public", "models", "drone.glb");

/** The glTF JSON chunk of a GLB file (header 12 bytes, then chunk length, chunk type "JSON", data). */
function glbJson(path: string): {
  nodes: { name?: string; children?: number[] }[];
  scenes: { nodes: number[] }[];
  extensionsUsed?: string[];
} {
  const buf = readFileSync(path);
  expect(buf.toString("ascii", 0, 4)).toBe("glTF");
  expect(buf.readUInt32LE(4)).toBe(2);
  const length = buf.readUInt32LE(12);
  expect(buf.toString("ascii", 16, 20)).toBe("JSON");
  return JSON.parse(buf.toString("utf8", 20, 20 + length));
}

describe("drone.glb", () => {
  it("is under the 1 MB budget (PROMPTS.md Phase 8a)", () => {
    expect(statSync(GLB).size).toBeLessThan(1_000_000);
  });

  it("has one child node per landing layer under the root, in order", () => {
    const gltf = glbJson(GLB);
    const rootIndex = gltf.scenes[0]?.nodes[0] ?? -1;
    const root = gltf.nodes[rootIndex];
    expect(root?.name).toBe("drone");
    const children = (root?.children ?? []).map((i) => gltf.nodes[i]?.name);
    expect(children).toEqual(LAYERS.map((l) => l.node));
  });

  it("needs no CDN decoder: meshopt, not Draco", () => {
    const used = glbJson(GLB).extensionsUsed ?? [];
    expect(used).toContain("EXT_meshopt_compression");
    expect(used).not.toContain("KHR_draco_mesh_compression");
  });
});

describe("scroll choreography", () => {
  it("is assembled at the top and fully exploded by mid-scroll", () => {
    expect(poseAt(0).explode).toBe(0);
    expect(poseAt(0.55).explode).toBe(1);
    expect(poseAt(1).explode).toBe(1);
  });

  it("explodes monotonically", () => {
    let prev = -1;
    for (let p = 0; p <= 1; p += 0.01) {
      const { explode } = poseAt(p);
      expect(explode).toBeGreaterThanOrEqual(prev);
      prev = explode;
    }
  });

  it("highlights no layer while exploding, then each layer once, bottom to top", () => {
    expect(activeLayerAt(0.3)).toBe(-1);
    const seen: number[] = [];
    for (let p = 0.55; p <= 1; p += 0.005) {
      const a = activeLayerAt(p);
      if (seen.at(-1) !== a) seen.push(a);
    }
    expect(seen).toEqual(LAYERS.map((_, i) => i));
  });
});

describe("headline.json", () => {
  it("cites one e2e run and holds whole, consistent figures", () => {
    expect(headline.run_id).toMatch(/^e2e-\d{8}T\d{6}Z-[0-9a-f]{4}$/);
    expect(headline.source).toContain(headline.run_id);
    expect(headline.correct_type_runs).toBeLessThanOrEqual(headline.runs);
    expect(headline.any_alert_runs).toBeLessThanOrEqual(headline.runs);
    expect(headline.reports_checked).toBeLessThanOrEqual(headline.reports_total);
    expect(headline.legit_lost).toBeLessThanOrEqual(headline.legit_sent);
  });
});
