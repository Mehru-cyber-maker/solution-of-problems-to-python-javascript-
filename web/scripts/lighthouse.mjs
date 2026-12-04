// Lighthouse gate (PROMPTS.md Phase 8a): performance and accessibility >= 90 on the public pages, with
// Lighthouse's default mobile emulation and simulated throttling. Expects a running production server
// (node scripts/serve-standalone.mjs). Writes lighthouse-report/<page>.html and summary.json.
// Usage: node scripts/lighthouse.mjs [baseUrl]   env: CHROME_PATH, LH_MIN (default 90)
import { spawn } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import * as chromeLauncher from "chrome-launcher";
import lighthouse from "lighthouse";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const args = process.argv.slice(2);
const serve = args.includes("--serve");
const positional = args.filter((a) => !a.startsWith("--"));
const base = serve
  ? `http://127.0.0.1:${positional[0] ?? "3100"}`
  : (positional[0] ?? "http://127.0.0.1:3100");
const min = Number(process.env.LH_MIN ?? 90);
const PAGES = [
  { name: "landing", path: "/" },
  { name: "login", path: "/login" },
];
const CATEGORIES = ["performance", "accessibility", "best-practices"];
const GATED = ["performance", "accessibility"];

const outDir = join(root, "lighthouse-report");
mkdirSync(outDir, { recursive: true });

/** Waits until the server answers, failing after `ms` (a port held by another process shows up here). */
async function waitFor(url, ms = 30_000) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    try {
      if ((await fetch(url)).ok) return;
    } catch {
      // not up yet
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`${url} did not answer within ${ms} ms`);
}

const server = serve
  ? spawn(process.execPath, [join(root, "scripts", "serve-standalone.mjs"), new URL(base).port], {
      stdio: ["ignore", "ignore", "inherit"],
    })
  : null;
await waitFor(`${base}/`);

const chrome = await chromeLauncher.launch({
  chromePath: process.env.CHROME_PATH,
  chromeFlags: ["--headless=new", "--no-sandbox", "--disable-gpu"],
});
const summary = [];
let failed = false;
try {
  for (const page of PAGES) {
    const result = await lighthouse(`${base}${page.path}`, {
      port: chrome.port,
      output: "html",
      logLevel: "error",
      onlyCategories: CATEGORIES,
    });
    if (!result) throw new Error(`no Lighthouse result for ${page.path}`);
    writeFileSync(join(outDir, `${page.name}.html`), result.report);
    const scores = Object.fromEntries(
      CATEGORIES.map((c) => [c, Math.round((result.lhr.categories[c]?.score ?? 0) * 100)]),
    );
    const audits = result.lhr.audits;
    const row = {
      page: page.path,
      ...scores,
      lcp_ms: Math.round(audits["largest-contentful-paint"]?.numericValue ?? 0),
      tbt_ms: Math.round(audits["total-blocking-time"]?.numericValue ?? 0),
      cls: Number((audits["cumulative-layout-shift"]?.numericValue ?? 0).toFixed(3)),
    };
    summary.push(row);
    const bad = GATED.filter((c) => scores[c] < min);
    if (bad.length) failed = true;
    console.log(
      `${page.path.padEnd(8)} ${CATEGORIES.map((c) => `${c} ${scores[c]}`).join("  ")}  ` +
        `LCP ${row.lcp_ms} ms  TBT ${row.tbt_ms} ms  CLS ${row.cls}${bad.length ? `  FAIL: ${bad.join(", ")} < ${min}` : ""}`,
    );
  }
} finally {
  await chrome.kill();
  server?.kill("SIGTERM");
}
writeFileSync(
  join(outDir, "summary.json"),
  JSON.stringify(
    { base, min, emulation: "Lighthouse default (mobile, simulated throttling)", pages: summary },
    null,
    2,
  ) + "\n",
);
process.exit(failed ? 1 : 0);
