// Lighthouse gate (PROMPTS.md Phase 8a): performance and accessibility >= 90 on the public pages, with
// Lighthouse's default mobile emulation and simulated throttling. Phase 8d adds the signed-in /anatomy page
// (accessibility >= 90; performance is reported, not gated): the script signs in to the mock data source in a
// tab, then runs Lighthouse in that tab without resetting its storage. Expects a running production server
// (node scripts/serve-standalone.mjs). Writes lighthouse-report/<page>.html and summary.json.
// Usage: node scripts/lighthouse.mjs [baseUrl]   env: CHROME_PATH, LH_MIN (default 90)
import { spawn } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import * as chromeLauncher from "chrome-launcher";
import lighthouse, { startFlow } from "lighthouse";
import puppeteer from "puppeteer-core";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const args = process.argv.slice(2);
const serve = args.includes("--serve");
const positional = args.filter((a) => !a.startsWith("--"));
const base = serve
  ? `http://127.0.0.1:${positional[0] ?? "3100"}`
  : (positional[0] ?? "http://127.0.0.1:3100");
const min = Number(process.env.LH_MIN ?? 90);
const CATEGORIES = ["performance", "accessibility", "best-practices"];
const PAGES = [
  { name: "landing", path: "/", gated: ["performance", "accessibility"] },
  { name: "login", path: "/login", gated: ["performance", "accessibility"] },
  // Mock-mode demo analyst; these credentials exist only in the mock bundle (src/lib/auth/mock.ts).
  {
    name: "anatomy",
    path: "/anatomy",
    gated: ["accessibility"],
    signIn: { email: "analyst@demo.sentinel", password: "demo-analyst" },
  },
];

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

/** Signs in through the login form in one tab, then audits the page in that tab (the session is per tab). */
async function signedIn(page) {
  const browser = await puppeteer.connect({ browserURL: `http://127.0.0.1:${chrome.port}` });
  try {
    const tab = await browser.newPage();
    await tab.goto(`${base}/login?next=${encodeURIComponent(page.path)}`, {
      waitUntil: "networkidle0",
    });
    await tab.type("#email", page.signIn.email);
    await tab.type("#password", page.signIn.password);
    await Promise.all([tab.waitForNavigation(), tab.keyboard.press("Enter")]);
    const flow = await startFlow(tab, {
      flags: { disableStorageReset: true, onlyCategories: CATEGORIES, logLevel: "error" },
    });
    await flow.navigate(`${base}${page.path}`);
    const lhr = (await flow.createFlowResult()).steps[0]?.lhr;
    if (!lhr) return undefined;
    return { lhr, report: await flow.generateReport() };
  } finally {
    await browser.disconnect();
  }
}
try {
  for (const page of PAGES) {
    const result = page.signIn
      ? await signedIn(page)
      : await lighthouse(`${base}${page.path}`, {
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
    const bad = page.gated.filter((c) => scores[c] < min);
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
