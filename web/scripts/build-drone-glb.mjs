// Builds public/models/drone.glb: a low-poly quadcopter in five layers, one node per service
// (names must match src/components/landing/layers.ts). Geometry comes from three.js primitives, is merged per
// material within each layer (a handful of draw calls), then quantised and meshopt-compressed.
// Deterministic: the same code always writes the same bytes. Usage: node scripts/build-drone-glb.mjs [--check]
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { Document, NodeIO } from "@gltf-transform/core";
import { EXTMeshoptCompression, KHRMeshQuantization } from "@gltf-transform/extensions";
import { meshopt, weld } from "@gltf-transform/functions";
import { MeshoptEncoder } from "meshoptimizer";
import * as THREE from "three";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";

const here = dirname(fileURLToPath(import.meta.url));
const out = join(here, "..", "public", "models", "drone.glb");

const COLOURS = {
  attacks: "#ff5c70",
  sensor: "#22d3ee",
  ml: "#a78bfa",
  backend: "#f6b73c",
  web: "#3ddc97",
  body: "#1b2434",
  dark: "#0d131e",
};

/** Place a geometry: rotation (radians, XYZ) then translation. */
function place(geo, [x, y, z] = [0, 0, 0], [rx, ry, rz] = [0, 0, 0], [sx, sy, sz] = [1, 1, 1]) {
  const m = new THREE.Matrix4().compose(
    new THREE.Vector3(x, y, z),
    new THREE.Quaternion().setFromEuler(new THREE.Euler(rx, ry, rz)),
    new THREE.Vector3(sx, sy, sz),
  );
  const g = geo.toNonIndexed();
  g.applyMatrix4(m);
  g.deleteAttribute("uv");
  return g;
}

const corners = [45, 135, 225, 315].map((d) => (d * Math.PI) / 180);
const ARM = 0.78;

/** Each layer: { node, parts: { materialKey: [geometries] } }, in assembled positions. */
const layers = [
  {
    node: "layer_attacks",
    parts: {
      attacks: [
        place(new THREE.BoxGeometry(1.0, 0.045, 0.06), [0, -0.42, 0.34]),
        place(new THREE.BoxGeometry(1.0, 0.045, 0.06), [0, -0.42, -0.34]),
      ],
      body: [
        ...[-0.32, 0.32].flatMap((x) =>
          [-0.34, 0.34].map((z) =>
            place(
              new THREE.CylinderGeometry(0.022, 0.022, 0.28, 6),
              [x, -0.29, z],
              [z > 0 ? -0.25 : 0.25, 0, 0],
            ),
          ),
        ),
        place(new THREE.BoxGeometry(0.34, 0.08, 0.2), [0, -0.2, 0]),
      ],
    },
  },
  {
    node: "layer_sensor",
    parts: {
      body: [
        place(new THREE.CylinderGeometry(0.34, 0.34, 0.06, 8), [0, -0.08, 0], [0, Math.PI / 8, 0]),
        ...corners.map((a) =>
          place(
            new THREE.BoxGeometry(ARM, 0.05, 0.075),
            [Math.cos(a) * ARM * 0.5, -0.08, Math.sin(a) * ARM * 0.5],
            [0, -a, 0],
          ),
        ),
        ...corners.map((a) =>
          place(new THREE.CylinderGeometry(0.07, 0.08, 0.12, 10), [
            Math.cos(a) * ARM,
            -0.03,
            Math.sin(a) * ARM,
          ]),
        ),
      ],
      sensor: [
        ...corners.map((a) =>
          place(
            new THREE.TorusGeometry(0.27, 0.016, 4, 20),
            [Math.cos(a) * ARM, 0.03, Math.sin(a) * ARM],
            [Math.PI / 2, 0, 0],
          ),
        ),
        ...corners.map((a, i) =>
          place(
            new THREE.BoxGeometry(0.46, 0.012, 0.05),
            [Math.cos(a) * ARM, 0.035, Math.sin(a) * ARM],
            [0, a + i * 0.6, 0],
          ),
        ),
        place(
          new THREE.CylinderGeometry(0.012, 0.012, 0.32, 5),
          [-0.24, 0.08, -0.12],
          [0, 0, 0.35],
        ),
        place(new THREE.SphereGeometry(0.03, 6, 4), [-0.3, 0.23, -0.12]),
      ],
    },
  },
  {
    node: "layer_ml",
    parts: {
      ml: [place(new THREE.BoxGeometry(0.42, 0.07, 0.3), [0, 0.05, 0])],
      dark: Array.from({ length: 7 }, (_, i) =>
        place(new THREE.BoxGeometry(0.018, 0.05, 0.26), [-0.18 + i * 0.06, 0.1, 0]),
      ),
    },
  },
  {
    node: "layer_backend",
    parts: {
      backend: [place(new THREE.BoxGeometry(0.36, 0.022, 0.36), [0, 0.16, 0])],
      dark: [
        place(new THREE.BoxGeometry(0.12, 0.03, 0.12), [0, 0.185, 0]),
        place(new THREE.BoxGeometry(0.06, 0.03, 0.06), [0.11, 0.185, 0.1]),
        place(new THREE.BoxGeometry(0.05, 0.025, 0.09), [-0.11, 0.182, -0.09]),
        ...[-1, 1].flatMap((sx) =>
          [-1, 1].map((sz) =>
            place(new THREE.CylinderGeometry(0.012, 0.012, 0.06, 6), [sx * 0.15, 0.2, sz * 0.15]),
          ),
        ),
      ],
    },
  },
  {
    node: "layer_web",
    parts: {
      web: [
        place(
          new THREE.SphereGeometry(0.36, 10, 5, 0, Math.PI * 2, 0, Math.PI / 2),
          [0, 0.22, 0],
          [0, 0, 0],
          [1, 0.48, 0.82],
        ),
      ],
      dark: [
        place(
          new THREE.CylinderGeometry(0.06, 0.07, 0.05, 10),
          [0.31, 0.27, 0],
          [0, 0, Math.PI / 2],
        ),
        place(new THREE.SphereGeometry(0.045, 8, 4), [0.335, 0.27, 0]),
      ],
    },
  },
];

const doc = new Document();
const buffer = doc.createBuffer();
const materials = Object.fromEntries(
  Object.entries(COLOURS).map(([key, hex]) => {
    const c = new THREE.Color(hex); // linear components, as glTF expects
    const isBody = key === "body" || key === "dark";
    return [
      key,
      doc
        .createMaterial(key)
        .setBaseColorFactor([c.r, c.g, c.b, 1])
        .setMetallicFactor(isBody ? 0.55 : 0.15)
        .setRoughnessFactor(isBody ? 0.45 : 0.5)
        .setEmissiveFactor(isBody ? [0, 0, 0] : [c.r * 0.18, c.g * 0.18, c.b * 0.18]),
    ];
  }),
);
const scene = doc.createScene("drone");
const root = doc.createNode("drone");
scene.addChild(root);

for (const layer of layers) {
  const mesh = doc.createMesh(layer.node);
  for (const [key, geos] of Object.entries(layer.parts)) {
    const merged = mergeGeometries(geos, false);
    merged.computeVertexNormals();
    const pos = doc
      .createAccessor()
      .setType("VEC3")
      .setArray(new Float32Array(merged.attributes.position.array))
      .setBuffer(buffer);
    const nrm = doc
      .createAccessor()
      .setType("VEC3")
      .setArray(new Float32Array(merged.attributes.normal.array))
      .setBuffer(buffer);
    mesh.addPrimitive(
      doc
        .createPrimitive()
        .setAttribute("POSITION", pos)
        .setAttribute("NORMAL", nrm)
        .setMaterial(materials[key]),
    );
  }
  root.addChild(doc.createNode(layer.node).setMesh(mesh));
}

await MeshoptEncoder.ready;
doc.createExtension(KHRMeshQuantization).setRequired(true);
await doc.transform(weld(), meshopt({ encoder: MeshoptEncoder, level: "medium" }));
const io = new NodeIO()
  .registerExtensions([EXTMeshoptCompression, KHRMeshQuantization])
  .registerDependencies({
    "meshopt.encoder": MeshoptEncoder,
  });
const bytes = Buffer.from(await io.writeBinary(doc));

if (process.argv.includes("--check")) {
  if (!readFileSync(out).equals(bytes)) {
    console.error("public/models/drone.glb is stale: run `npm run gen:drone`");
    process.exit(1);
  }
  console.log("drone.glb is current");
} else {
  writeFileSync(out, bytes);
  console.log(`wrote ${out}: ${bytes.length} bytes`);
}
