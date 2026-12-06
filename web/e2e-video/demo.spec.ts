import { mkdirSync } from "node:fs";

import { expect, test, type Page } from "@playwright/test";

import { ADMIN, signIn } from "../e2e/helpers";

/**
 * The demo walkthrough on mock data (Phase 10, `make demo-video`): landing -> live airspace with the injection
 * attack's red packets -> the alert and the agent's investigation -> admin approval -> active block -> drone
 * anatomy. Every figure on screen comes from the app (mock data and docs/evaluation.md), never from this script.
 * Captions are a video overlay added here, outside the app's DOM tree, so they never change what the app shows.
 */

const OUT = process.env.DEMO_VIDEO_OUT ?? "demo-video/sentinel-demo.webm";
/** How long each caption stays on screen before the next action (ms). */
const BEAT = Number(process.env.DEMO_VIDEO_BEAT_MS ?? 2_500);

async function caption(page: Page, step: string, text: string): Promise<void> {
  await page.evaluate(
    ([s, t]) => {
      let el = document.getElementById("demo-caption");
      if (!el) {
        el = document.createElement("div");
        el.id = "demo-caption";
        el.setAttribute("aria-hidden", "true");
        el.style.cssText =
          "position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:2147483647;" +
          "max-width:80%;padding:10px 18px;border-radius:10px;background:rgba(3,7,18,.88);" +
          "color:#f8fafc;font:600 18px/1.35 system-ui,sans-serif;box-shadow:0 6px 24px rgba(0,0,0,.4);" +
          "pointer-events:none;text-align:center";
        document.body.appendChild(el);
      }
      el.textContent = `${s}  ${t}`;
    },
    [step, text],
  );
  await page.waitForTimeout(BEAT);
}

test("demo walkthrough", async ({ page }) => {
  // 1. Landing
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await caption(
    page,
    "1/6",
    "DroneNet Sentinel: an inline sensor between simulated drones and their ground station",
  );
  for (let i = 0; i < 8; i++) {
    await page.mouse.wheel(0, 450);
    await page.waitForTimeout(450);
  }
  await caption(
    page,
    "1/6",
    "Five services: sensor proxy, attack simulator, ML detection, backend + AI agent, web",
  );

  // 2. Live airspace: normal flight, then the injection attack's red packets
  await signIn(page, ADMIN, "/airspace?render=3d");
  await expect(page.getByTestId("airspace-scene")).toHaveAttribute("data-ready", "true");
  await caption(
    page,
    "2/6",
    "Live airspace: three drones and the ground station, every packet decoded by the proxy",
  );
  const attacker = page.getByTestId("node-list").locator('li[data-flagged="true"]');
  await expect(attacker).toContainText("command injection", { timeout: 20_000 });
  await caption(
    page,
    "2/6",
    "An unknown sender injects commands: its packets turn red and change shape",
  );
  await page.getByLabel("Malicious only").check();
  await caption(page, "2/6", "Malicious only: just the attacker's packets");

  // 3. The alert, with its evidence and model explanation
  await page.goto("/alerts?status=awaiting_approval&type=command_injection");
  const item = page.getByTestId("alerts-list").locator("button[data-alert-id]").first();
  await item.click();
  const detail = page.getByTestId("alert-detail");
  await expect(detail).toBeVisible();
  await caption(
    page,
    "3/6",
    "The alert: attack type, score, the evidence packets and the features behind it",
  );
  await detail.getByTestId("evidence").scrollIntoViewIfNeeded();
  await caption(
    page,
    "3/6",
    "The evidence: the exact messages (Redis stream IDs) that fired the alert",
  );
  // A fast-path rule alert has no feature contributions; a model alert shows them (TreeSHAP).
  const shap = detail.getByTestId("shap-bars");
  if ((await shap.count()) > 0 && (await shap.first().isVisible())) {
    await shap.first().scrollIntoViewIfNeeded();
    await caption(page, "3/6", "Why the model fired: the top feature contributions (TreeSHAP)");
  }

  // 4. The agent's investigation
  const timeline = page.getByTestId("agent-timeline").first();
  await timeline.scrollIntoViewIfNeeded();
  await expect(timeline.locator("[data-kind=final]")).toBeVisible();
  await caption(
    page,
    "4/6",
    "Sentinel investigates with tools and cites message IDs; a checker verifies every number",
  );

  // 5. Human approval -> block
  const approval = detail.locator('[data-testid=approval][data-status="pending"]');
  await approval.scrollIntoViewIfNeeded();
  await caption(
    page,
    "5/6",
    "The agent cannot block: it asks. The target comes from the evidence, not from the LLM",
  );
  await approval.getByRole("button", { name: "Approve block" }).click();
  const form = page.getByTestId("approve-form");
  await form
    .getByRole("textbox")
    .pressSequentially("Unknown sys_id sending commands; confirmed by the evidence.", {
      delay: 25,
    });
  await form.getByRole("button", { name: "Approve and block" }).click();
  await expect(page.getByTestId("action-notice")).toContainText("Approved");
  const block = detail.locator('[data-testid=block][data-status="active"]');
  await expect(block).toBeVisible();
  await block.scrollIntoViewIfNeeded();
  await caption(
    page,
    "5/6",
    "An admin approves with a reason (audited): the proxy now drops the attacker's packets",
  );
  await expect(page.getByTestId("alert-status")).toHaveText("Resolved");

  // 6. Drone anatomy
  await page.goto("/anatomy?component=cmp_fc&threat=T-FC-01&render=3d");
  const scene = page.getByTestId("anatomy-scene");
  await expect(scene).toHaveAttribute("data-render-mode", "3d");
  await expect(scene.locator("canvas")).toBeVisible({ timeout: 30_000 });
  await caption(
    page,
    "6/6",
    "Drone anatomy: which hardware component each attack reaches, and how it is detected",
  );
  await page.getByRole("tab", { name: "Detection" }).click();
  await caption(
    page,
    "6/6",
    "Figures from the measured evaluation (docs/evaluation.md), never hard-coded",
  );

  const video = page.video();
  await page.close();
  if (video) {
    mkdirSync(OUT.split("/").slice(0, -1).join("/") || ".", { recursive: true });
    await video.saveAs(OUT);
  }
});
