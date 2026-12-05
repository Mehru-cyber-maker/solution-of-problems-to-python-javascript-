// Builds public/models/anatomy.glb for the Drone Anatomy page (docs/drone-anatomy.md §7, ADR-0015): a procedural
// low-poly quadcopter with one node per catalogue component (cmp_fc, cmp_gnss, ...) plus `shell` (frame, arms,
// canopy, props, landing gear). Each component node sits at its catalogue camera target, so the page can place
// pins, explode parts outward and fly the camera to the same point. Geometry is local to the node.
// Deterministic: the same code always writes the same bytes. Usage: node scripts/build-anatomy-glb.mjs [--check]
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { Document, NodeIO } from "@gltf-transform/core";
import { EXTMeshoptCompression, KHRMeshQuantization } from "@gltf-transform/extensions";
import { meshopt, weld } from "@gltf-transform/functions";
import yaml from "js-yaml";
import { MeshoptEncoder } from "meshoptimizer";
import * as THREE from "three";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..", "..");
const out = join(here, "..", "public", "models", "anatomy.glb");
const catalogue = yaml.load(
  readFileSync(join(root, "common", "dronenet_common", "components.yaml"), "utf8"),
  { schema: yaml.JSON_SCHEMA },
);
const CENTRE = Object.fromEntries(catalogue.components.map((c) => [c.id, c.camera.target]));

const COLOURS = {
  frame: "#1b2434",
  dark: "#0d131e",
  canopy: "#2a3a55",
  prop: "#3a4a63",
  pcb: "#1f6f5c",
  chip: "#2d3a4f",
  metal: "#8a96a8",
  gnss: "#e8eef7",
  battery: "#f6b73c",
  radio: "#22d3ee",
  camera: "#a78bfa",
  motor: "#c7ced9",
  mission: "#3ddc97",
};

/** Place a geometry: rotation (radians, XYZ), then translation, then non-uniform scale (applied first). */
function place(geo, [x, y, z] = [0, 0, 0], [rx, ry, rz] = [0, 0, 0], [sx, sy, sz] = [1, 1, 1]) {
  const m = new THREE.Matrix4().compose(
    new THREE.Vector3(x, y, z),
    new THREE.Quaternion().setFromEuler(new THREE.Euler(rx, ry, rz)),
    new THREE.Vector3(sx, sy, sz),
  );
  const g = geo.index ? geo.toNonIndexed() : geo.clone();
  g.applyMatrix4(m);
  g.deleteAttribute("uv");
  return g;
}
const box = (w, h, d) => new THREE.BoxGeometry(w, h, d);
const cyl = (r1, r2, h, s = 10) => new THREE.CylinderGeometry(r1, r2, h, s);

const ARM = 0.707; // corner distance: the ESC/motor pods sit at (±0.5, y, ±0.5)
const corners = [45, 135, 225, 315].map((d) => (d * Math.PI) / 180);
const cornerXZ = (a) => [Math.cos(a) * ARM, Math.sin(a) * ARM];

/** Geometry per node, by material, in the node's local frame (origin = the catalogue camera target). */
function parts(id) {
  switch (id) {
    case "shell":
      return {
        frame: [
          place(cyl(0.24, 0.24, 0.025, 8), [0, 0.02, 0], [0, Math.PI / 8, 0]),
          place(cyl(0.24, 0.24, 0.02, 8), [0, -0.06, 0], [0, Math.PI / 8, 0]),
          ...corners.map((a) => {
            const [x, z] = cornerXZ(a);
            return place(box(ARM - 0.18, 0.035, 0.06), [x * 0.6, 0.0, z * 0.6], [0, -a, 0]);
          }),
          ...[-1, 1].map((s) =>
            place(box(0.03, 0.2, 0.03), [s * 0.16, -0.17, 0.12], [0.2, 0, s * 0.25]),
          ),
          ...[-1, 1].map((s) =>
            place(box(0.03, 0.2, 0.03), [s * 0.16, -0.17, -0.12], [-0.2, 0, s * 0.25]),
          ),
          ...[-1, 1].map((s) => place(box(0.04, 0.025, 0.5), [s * 0.22, -0.27, 0])),
        ],
        canopy: [
          place(
            new THREE.SphereGeometry(0.26, 12, 6, 0, Math.PI * 2, 0, Math.PI / 2),
            [0, 0.035, 0],
            [0, 0, 0],
            [1, 0.62, 1.05],
          ),
        ],
        prop: corners.flatMap((a, i) => {
          const [x, z] = cornerXZ(a);
          return [
            place(box(0.44, 0.008, 0.04), [x, 0.125, z], [0, a + i * 0.7, 0]),
            place(new THREE.TorusGeometry(0.24, 0.008, 4, 24), [x, 0.125, z], [Math.PI / 2, 0, 0]),
          ];
        }),
      };
    case "cmp_fc":
      return {
        pcb: [place(box(0.2, 0.03, 0.16))],
        dark: [
          place(box(0.06, 0.015, 0.03), [0.0, 0.02, -0.065]),
          ...[-0.06, -0.02, 0.02, 0.06].map((x) =>
            place(box(0.02, 0.012, 0.012), [x, 0.018, 0.075]),
          ),
        ],
      };
    case "cmp_imu":
      return {
        chip: [place(box(0.05, 0.015, 0.05))],
        metal: [place(box(0.03, 0.012, 0.03), [0, 0.013, 0])],
      };
    case "cmp_baro":
      return {
        chip: [place(box(0.045, 0.012, 0.045))],
        gnss: [place(cyl(0.017, 0.02, 0.025, 8), [0, 0.018, 0])], // foam cap
      };
    case "cmp_mission":
      return {
        chip: [place(box(0.05, 0.012, 0.035))],
        mission: [
          place(new THREE.OctahedronGeometry(0.018, 0), [0, 0.045, 0]),
          place(cyl(0.003, 0.003, 0.03, 4), [0, 0.022, 0]),
        ],
      };
    case "cmp_gnss":
      return {
        gnss: [place(cyl(0.07, 0.075, 0.03, 16)), place(cyl(0.045, 0.05, 0.012, 16), [0, 0.02, 0])],
        metal: [place(cyl(0.008, 0.008, 0.36, 6), [0, -0.195, 0])],
      };
    case "cmp_mag":
      return { chip: [place(box(0.045, 0.022, 0.045))] };
    case "cmp_telemetry":
      return {
        radio: [place(box(0.09, 0.025, 0.055))],
        dark: [
          place(cyl(0.007, 0.007, 0.14, 6), [-0.03, 0.07, -0.01], [0.25, 0, 0.35]),
          place(cyl(0.012, 0.012, 0.03, 6), [-0.03, 0.01, -0.01]),
        ],
      };
    case "cmp_rc":
      return {
        radio: [place(box(0.05, 0.016, 0.035))],
        dark: [
          place(cyl(0.004, 0.004, 0.1, 4), [0.02, 0.04, 0.0], [0, 0, -0.7]),
          place(cyl(0.004, 0.004, 0.1, 4), [0.02, 0.04, 0.0], [0.7, 0, 0]),
        ],
      };
    case "cmp_esc":
      // All four motor pods, relative to the front-right one (the catalogue target).
      return {
        motor: corners.map((a) => {
          const [x, z] = cornerXZ(a);
          return place(cyl(0.065, 0.07, 0.07, 12), [x - 0.5, 0.02, z - 0.5]);
        }),
        pcb: corners.map((a) => {
          const [x, z] = cornerXZ(a);
          return place(
            box(0.09, 0.012, 0.045),
            [x * 0.72 - 0.5, -0.03, z * 0.72 - 0.5],
            [0, -a, 0],
          );
        }),
        dark: corners.map((a) => {
          const [x, z] = cornerXZ(a);
          return place(cyl(0.02, 0.02, 0.03, 8), [x - 0.5, 0.07, z - 0.5]);
        }),
      };
    case "cmp_battery":
      return {
        battery: [place(box(0.3, 0.08, 0.14))],
        dark: [
          place(box(0.05, 0.03, 0.03), [0.17, 0.0, 0.03]),
          place(cyl(0.006, 0.006, 0.08, 4), [0.15, 0.03, -0.05], [0, 0, 1.2]),
        ],
      };
    case "cmp_companion":
      return {
        pcb: [place(box(0.12, 0.012, 0.08))],
        metal: Array.from({ length: 6 }, (_, i) =>
          place(box(0.008, 0.02, 0.05), [-0.035 + i * 0.014, 0.016, 0]),
        ),
      };
    case "cmp_payload":
      return {
        camera: [place(box(0.08, 0.06, 0.07))],
        dark: [
          place(cyl(0.022, 0.025, 0.03, 12), [0, 0, 0.05], [Math.PI / 2, 0, 0]),
          place(box(0.1, 0.012, 0.012), [0, 0.06, 0]),
          ...[-1, 1].map((s) => place(box(0.012, 0.07, 0.012), [s * 0.05, 0.03, 0])),
        ],
        metal: [place(cyl(0.008, 0.008, 0.07, 6), [0, 0.1, 0])],
      };
    default:
      throw new Error(`no geometry for ${id}`);
  }
}

const doc = new Document();
const buffer = doc.createBuffer();
const materials = Object.fromEntries(
  Object.entries(COLOURS).map(([key, hex]) => {
    const c = new THREE.Color(hex); // linear components, as glTF expects
    const metallic = ["frame", "dark", "metal", "motor"].includes(key) ? 0.55 : 0.15;
    return [
      key,
      doc
        .createMaterial(key)
        .setBaseColorFactor([c.r, c.g, c.b, 1])
        .setMetallicFactor(metallic)
        .setRoughnessFactor(0.5),
    ];
  }),
);
const scene = doc.createScene("anatomy");
const drone = doc.createNode("drone");
scene.addChild(drone);

function addNode(id, translation) {
  const mesh = doc.createMesh(id);
  for (const [key, geos] of Object.entries(parts(id))) {
    const merged = mergeGeometries(geos, false);
    merged.computeVertexNormals();
    const accessor = (arr) =>
      doc.createAccessor().setType("VEC3").setArray(new Float32Array(arr)).setBuffer(buffer);
    mesh.addPrimitive(
      doc
        .createPrimitive()
        .setAttribute("POSITION", accessor(merged.attributes.position.array))
        .setAttribute("NORMAL", accessor(merged.attributes.normal.array))
        .setMaterial(materials[key]),
    );
  }
  // The mesh sits on a child node: quantisation adjusts that child's transform, so the named node keeps the
  // exact catalogue position (pins, explode direction and camera targets use it).
  const node = doc.createNode(id).setTranslation(translation);
  node.addChild(doc.createNode(`${id}_mesh`).setMesh(mesh));
  drone.addChild(node);
}

addNode("shell", [0, 0, 0]);
for (const c of catalogue.components) {
  if (c.mesh_node !== c.id) throw new Error(`${c.id}: mesh_node must equal id`);
  addNode(c.id, CENTRE[c.id]);
}

await MeshoptEncoder.ready;
doc.createExtension(KHRMeshQuantization).setRequired(true);
await doc.transform(weld(), meshopt({ encoder: MeshoptEncoder, level: "medium" }));
const io = new NodeIO()
  .registerExtensions([EXTMeshoptCompression, KHRMeshQuantization])
  .registerDependencies({ "meshopt.encoder": MeshoptEncoder });
const bytes = Buffer.from(await io.writeBinary(doc));

if (process.argv.includes("--check")) {
  let current = Buffer.alloc(0);
  try {
    current = readFileSync(out);
  } catch {
    // missing: stale
  }
  if (!current.equals(bytes)) {
    console.error("public/models/anatomy.glb is stale: run `npm run gen:anatomy`");
    process.exit(1);
  }
  console.log("anatomy.glb is current");
} else {
  writeFileSync(out, bytes);
  console.log(`wrote ${out}: ${bytes.length} bytes`);
}
