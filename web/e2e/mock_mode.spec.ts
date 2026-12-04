import { expect, test } from "@playwright/test";

import { ADMIN, signIn, watchErrors } from "./helpers";

/** FR-52: in mock mode the UI runs with no backend at all, and still shows scripted attacks. */
test("mock mode makes no backend requests and streams the scripted feed", async ({
  page,
  baseURL,
}) => {
  const external: string[] = [];
  page.on("request", (r) => {
    if (!r.url().startsWith(baseURL ?? "") && !r.url().startsWith("data:")) external.push(r.url());
  });
  page.on("websocket", (ws) => external.push(ws.url()));
  const errors = watchErrors(page);

  await signIn(page, ADMIN);
  await expect(page.getByTestId("connection")).toContainText("Mock feed");

  // The first scripted attack (command injection) is raised 6.1 s into the cycle.
  await expect(page.getByTestId("alert-list").getByRole("listitem").first()).toBeVisible({
    timeout: 15_000,
  });
  await expect(page.getByTestId("agent-steps").getByRole("listitem").first()).toBeVisible({
    timeout: 5_000,
  });

  expect(external).toEqual([]);
  expect(errors).toEqual([]);
});
