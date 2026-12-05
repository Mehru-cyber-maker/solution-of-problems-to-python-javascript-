import { execFileSync } from "node:child_process";
import { existsSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { contractErrors } from "@/test/contracts";

import {
  COMPONENTS,
  COMPONENT_IDS,
  DOCS_EVALUATION,
  FEATURE_COMPONENTS,
  anatomyHref,
  componentMetrics,
  componentShap,
  demoScenarios,
  findThreat,
  liveRisk,
  riskLevel,
  scenarioCommand,
  severityWeight,
  type Evaluation,
} from "./model";

const WEB = join(__dirname, "..", "..", "..");
const ROOT = join(WEB, "..");
const GLB = join(WEB, "public", "models", "anatomy.glb");

function glbJson(path: string): {
  nodes: { name?: string; children?: number[]; translation?: number[] }[];
  scenes: { nodes: number[] }[];
  extensionsUsed?: string[];
} {
  const buf = readFileSync(path);
  expect(buf.toString("ascii", 0, 4)).toBe("glTF");
  const length = buf.readUInt32LE(12);
  return JSON.parse(buf.toString("utf8", 20, 20 + length));
}

describe("component catalogue (docs/drone-anatomy.md §9)", () => {
  it("is generated from components.yaml and every entry matches component.schema.json", () => {
    for (const script of ["build-components.mjs", "build-anatomy-metrics.mjs"]) {
      expect(() =>
        execFileSync(process.execPath, [`scripts/${script}`, "--check"], {
          cwd: WEB,
          stdio: "pipe",
        }),
      ).not.toThrow();
    }
    expect(COMPONENTS).toHaveLength(12);
    for (const c of COMPONENTS) expect(contractErrors("component", c)).toEqual([]);
  });

  it("every GLB component node has a catalogue entry and vice versa, placed at its camera target", () => {
    const gltf = glbJson(GLB);
    const root = gltf.nodes[gltf.scenes[0]?.nodes[0] ?? -1];
    const children = (root?.children ?? []).map((i) => gltf.nodes[i]);
    const names = children.map((n) => n?.name);
    expect(names).toEqual(["shell", ...COMPONENT_IDS]);
    for (const c of COMPONENTS) {
      const node = children.find((n) => n?.name === c.mesh_node);
      expect(node?.translation?.map((v) => Math.round(v * 1000) / 1000)).toEqual(c.camera.target);
    }
  });

  it("the anatomy model is small and needs no CDN decoder", () => {
    expect(statSync(GLB).size).toBeLessThan(1_500_000);
    const used = glbJson(GLB).extensionsUsed ?? [];
    expect(used).toContain("EXT_meshopt_compression");
    expect(used).not.toContain("KHR_draco_mesh_compression");
  });

  it("no documented-only threat exposes a command or a demo; every simulated one has a scenario file", () => {
    const demo = demoScenarios();
    const demoThreats = new Set(demo.flatMap((d) => d.threat_ids));
    for (const c of COMPONENTS) {
      for (const t of c.threats) {
        if (t.simulated) {
          expect(t.scenario).toBeTruthy();
          expect(existsSync(join(ROOT, t.scenario ?? "-"))).toBe(true);
          expect(scenarioCommand(t)).toBe(`python -m attacks run ${t.scenario}`);
          expect(demoThreats.has(t.threat_id)).toBe(true);
        } else {
          expect(t.scenario).toBeNull();
          expect(scenarioCommand(t)).toBeNull();
          expect(demoThreats.has(t.threat_id)).toBe(false);
        }
      }
    }
  });

  it("tags every feature with known components", () => {
    for (const tags of Object.values(FEATURE_COMPONENTS)) {
      expect(tags.length).toBeGreaterThan(0);
      for (const t of tags) expect(COMPONENT_IDS).toContain(t);
    }
  });

  it("builds deep links and finds threats", () => {
    expect(anatomyHref("cmp_gnss", "T-GNSS-01")).toBe(
      "/anatomy?component=cmp_gnss&threat=T-GNSS-01",
    );
    expect(findThreat("T-GNSS-01")?.[0].id).toBe("cmp_gnss");
    expect(findThreat("T-NOPE")).toBeUndefined();
  });
});

describe("live risk (same rule as backend/app/components.py)", () => {
  const alert = (
    id: string,
    attack_type: string,
    score: number,
    affected: string[],
    status = "open",
  ) =>
    ({
      alert_id: id,
      attack_type,
      score,
      affected_components: affected,
      status,
    }) as Parameters<typeof liveRisk>[0][number];

  it("is the max of active alert score × severity weight", () => {
    const risk = liveRisk([
      alert("a", "gps_tampering", 0.9, ["cmp_gnss"]),
      alert("b", "gps_tampering", 0.5, ["cmp_gnss"]),
      alert("c", "gps_tampering", 1.0, ["cmp_gnss"], "resolved"),
      alert("d", "telemetry_tampering", 0.6, ["cmp_imu", "cmp_unknown"], "awaiting_approval"),
    ]);
    const gnss = risk.cmp_gnss;
    expect(gnss?.score).toBeCloseTo(0.9 * severityWeight("cmp_gnss", "gps_tampering"), 4);
    expect(gnss?.active_alerts).toBe(2);
    expect(gnss?.top_alert_id).toBe("a");
    expect(risk.cmp_imu?.score).toBeCloseTo(
      0.6 * severityWeight("cmp_imu", "telemetry_tampering"),
      4,
    );
    expect(risk.cmp_fc?.level).toBe("none");
  });

  it("levels", () => {
    expect([0, 0.1, 0.4, 0.74, 0.75, 1].map(riskLevel)).toEqual([
      "none",
      "low",
      "medium",
      "medium",
      "high",
      "high",
    ]);
  });
});

describe("metrics and SHAP", () => {
  it("mock figures are the docs/evaluation.md tables", () => {
    const doc = readFileSync(join(ROOT, "docs", "evaluation.md"), "utf8");
    const row = doc.split("\n").find((l) => l.startsWith("| gps_tampering | 1.000"));
    expect(row).toBeTruthy();
    const m = componentMetrics("cmp_gnss", DOCS_EVALUATION);
    const gps = m.per_type.find((t) => t.attack_type === "gps_tampering");
    const cells = (row ?? "").split("|").map((c) => c.trim());
    expect(gps?.precision).toBe(Number(cells[2]));
    expect(gps?.f1).toBe(Number(cells[4]));
    expect(gps?.baseline_f1).toBe(Number(cells[7]));
    expect(m.model_version).toBe(/\| Model version \| `([^`]+)`/.exec(doc)?.[1]);
  });

  it("everything is null without an evaluation", () => {
    const m = componentMetrics("cmp_imu", null);
    expect(m.model_version).toBeNull();
    for (const t of m.per_type) {
      expect(Object.entries(t).filter(([k, v]) => k !== "attack_type" && v !== null)).toEqual([]);
    }
    expect(componentShap("cmp_imu", null).features).toEqual([]);
  });

  it("groups SHAP by component like the backend", () => {
    const ev: Evaluation = {
      model_version: "x",
      shap_global: {
        gps_tampering: { gps_max_speed: 2, unknown_sys_id_count: 1 },
        flooding: { msg_rate: 3 },
      },
    };
    const s = componentShap("cmp_gnss", ev);
    expect(s.share.gps_tampering).toBeCloseTo(0.6667, 4);
    expect(s.features.map((f) => f.feature)).toEqual(["gps_max_speed"]);
    expect(s.by_component.flooding).toEqual({ cmp_telemetry: 3 });
  });
});
