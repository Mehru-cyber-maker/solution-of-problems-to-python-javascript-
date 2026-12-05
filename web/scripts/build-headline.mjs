// Extracts the landing page's headline figures from a committed end-to-end run (e2e/results/<run_id>.json),
// so every number on the page has a source: src/content/headline.json carries the run ID and commit.
// Usage: node scripts/build-headline.mjs [results.json] [--check]
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..", "..");
const out = join(here, "..", "src", "content", "headline.json");
const args = process.argv.slice(2).filter((a) => !a.startsWith("--"));
const resultsDir = join(root, "e2e", "results");
// Default: the run docs/evaluation.md cites in its generated e2e section, so the page and the report agree.
function citedRun() {
  const doc = readFileSync(join(root, "docs", "evaluation.md"), "utf8");
  const block = doc.split("<!-- e2e:begin -->")[1]?.split("<!-- e2e:end -->")[0] ?? "";
  const id = /e2e-\d{8}T\d{6}Z-[0-9a-f]{4}/.exec(block)?.[0];
  if (!id) throw new Error("docs/evaluation.md cites no e2e run");
  const match = readdirSync(resultsDir).find((f) => f === `${id}.json`);
  if (!match) throw new Error(`e2e/results/${id}.json is missing`);
  return join(resultsDir, match);
}
const file = args[0] ?? citedRun();
const r = JSON.parse(readFileSync(file, "utf8"));

const legit = Object.values(r.legit.phases).reduce(
  (acc, p) => ({ sent: acc.sent + p.sent, lost: acc.lost + p.lost }),
  { sent: 0, lost: 0 },
);
const applied = r.approvals.filter((a) => a.published).map((a) => a.applied_s);
const o = r.detection.overall;
const doc = {
  source: relative(root, file),
  run_id: r.meta.run_id,
  commit: r.meta.commit,
  started_utc: r.meta.started_utc,
  model_version: r.meta.model_version,
  runs: o.runs,
  attack_types: r.meta.attack_types.length,
  first_alert_p95_ms: Math.round(o.first_any_ms.p95),
  any_alert_runs: Math.round(o.any_alert_rate * o.runs),
  correct_type_runs: o.detected,
  false_alarms: r.false_alarms_normal.alerts,
  normal_minutes: Math.round(r.false_alarms_normal.normal_s / 60),
  legit_sent: legit.sent,
  legit_lost: legit.lost,
  blocks: applied.length,
  block_applied_max_s: Math.round(Math.max(...applied) * 100) / 100,
  reports_checked: r.agent.checker_ok,
  reports_total: r.agent.alerts_investigated,
  macro_f1_xgb: Math.round(r.repro.reference.macro_f1.xgb * 1000) / 1000,
};
const text = JSON.stringify(doc, null, 2) + "\n";
if (process.argv.includes("--check")) {
  if (readFileSync(out, "utf8") !== text) {
    console.error("src/content/headline.json is stale: run `npm run gen:headline`");
    process.exit(1);
  }
  console.log("headline figures are current");
} else {
  writeFileSync(out, text);
  console.log(text);
}
