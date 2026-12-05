// Copies the component catalogue (common/dronenet_common/components.yaml, ADR-0015) into
// src/content/components.json, so the Drone Anatomy page has the same catalogue in mock mode as the
// backend serves at /api/components. The YAML is the single source; this file is generated.
// Usage: node scripts/build-components.mjs [--check]
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import yaml from "js-yaml";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..", "..");
const src = join(root, "common", "dronenet_common", "components.yaml");
const out = join(here, "..", "src", "content", "components.json");

const data = yaml.load(readFileSync(src, "utf8"), { schema: yaml.JSON_SCHEMA });
if (!data || !Array.isArray(data.components))
  throw new Error("components.yaml has no components list");
const version = data.schema_version ?? 1;
const ids = new Set();
for (const c of data.components) {
  if (ids.has(c.id)) throw new Error(`duplicate component ${c.id}`);
  ids.add(c.id);
}
const featureComponents = data.feature_components ?? {};
for (const [feature, tags] of Object.entries(featureComponents)) {
  for (const t of tags) if (!ids.has(t)) throw new Error(`${feature}: unknown component ${t}`);
}
const doc = {
  source: relative(root, src),
  components: data.components.map((c) => ({ schema_version: version, ...c })),
  feature_components: featureComponents,
};
const text = JSON.stringify(doc, null, 2) + "\n";
if (process.argv.includes("--check")) {
  let current = "";
  try {
    current = readFileSync(out, "utf8");
  } catch {
    // missing: stale
  }
  if (current !== text) {
    console.error("src/content/components.json is stale: run `npm run gen:components`");
    process.exit(1);
  }
  console.log("component catalogue is current");
} else {
  writeFileSync(out, text);
  console.log(`wrote ${relative(root, out)} (${doc.components.length} components)`);
}
