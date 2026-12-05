// Serves the production build the way the Docker image does (.next/standalone/server.js plus the static
// assets and public/ that the standalone output leaves out), for Playwright and Lighthouse.
// Usage: node scripts/serve-standalone.mjs [port]   (run `npm run build` first; NEXT_DIST_DIR picks the build)
import { spawn } from "node:child_process";
import { cpSync, existsSync, rmSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const distDir = process.env.NEXT_DIST_DIR || ".next";
const standalone = join(root, distDir, "standalone");
const server = join(standalone, "server.js");
if (!existsSync(server)) {
  console.error("no standalone build: run `npm run build` first");
  process.exit(1);
}
for (const [from, to] of [
  [join(root, distDir, "static"), join(standalone, distDir, "static")],
  [join(root, "public"), join(standalone, "public")],
]) {
  rmSync(to, { recursive: true, force: true });
  cpSync(from, to, { recursive: true });
}
const port = process.argv[2] ?? process.env.PORT ?? "3000";
const child = spawn(process.execPath, [server], {
  stdio: "inherit",
  env: { ...process.env, PORT: port, HOSTNAME: "127.0.0.1", NEXT_TELEMETRY_DISABLED: "1" },
});
for (const sig of ["SIGINT", "SIGTERM"]) process.on(sig, () => child.kill(sig));
child.on("exit", (code) => process.exit(code ?? 0));
