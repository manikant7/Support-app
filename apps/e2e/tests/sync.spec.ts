/** Connects the demo system, which `deploy/compose/e2e.yaml` turns on. */

import { AxeBuilder } from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

async function signIn(page: Page, name: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(`${name}@example.com`);
  await page.getByLabel("Password").fill("demo-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
}

/** Checks what is on the screen, also on a phone. */
async function checkLook(page: Page, name: string) {
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 800 });
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow, `${name} at ${width}px`).toBeLessThanOrEqual(0);
    const { violations } = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    await page.screenshot({
      path: `results/screens/sync-${name.replaceAll(" ", "-")}-${width}.png`,
      fullPage: true,
    });
    expect(
      violations.map(({ id, nodes }) => [id, nodes.map((node) => node.html)]),
      `${name} at ${width}px`,
    ).toEqual([]);
  }
  await page.setViewportSize({ width: 1280, height: 800 });
}

test("an administrator connects another system, and tickets are the same on both sides", async ({
  page,
}) => {
  test.setTimeout(240_000);
  // Its own site, so that the test can be repeated.
  const site = `run-${Date.now()}`;
  const name = `Acme ${site}`;
  await signIn(page, "admin");
  await page.goto("/admin/connections");
  await page.getByRole("button", { name: "Add a connection" }).click();
  await page.getByRole("combobox", { name: "System", exact: true }).selectOption("Demo system");
  await page.getByLabel("Name", { exact: true }).fill(name);
  await page.getByLabel(/^Site/).fill(site);
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
  await page.getByRole("button", { name: "Test", exact: true }).click();
  await expect(page.getByText(/^It works\./)).toBeVisible();
  await checkLook(page, "connection");

  await page.getByRole("button", { name: "Link a project" }).click();
  await page.getByLabel(`Part of ${name}`).selectOption("Service desk");
  await page.getByLabel("Project here").selectOption("Internal operations");
  await page.getByRole("button", { name: "Continue" }).click();

  await page.getByLabel("Direction", { exact: true }).first().selectOption("Both ways");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText("Saved.")).toBeVisible();
  await expect(page.getByText(/These are suggestions/)).toBeVisible();
  await checkLook(page, "mapping");
  await page.getByRole("button", { name: "Save fields" }).click();
  await expect(page.getByText(/These are suggestions/)).toBeHidden();

  await page.getByRole("button", { name: "Show the preview" }).click();
  await expect(page.getByText(`There are 3 tickets in ${name}.`)).toBeVisible();
  await expect(page.getByText("Printer on the second floor is offline")).toBeVisible();
  await page.getByLabel("All of them").check();
  await page.getByRole("button", { name: "Start", exact: true }).click();
  await expect(page.getByText("Running")).toBeVisible({ timeout: 90_000 });

  await page.goto(`/admin/connections`);
  await page.getByRole("link", { name }).click();
  await page.getByRole("link", { name: "Log", exact: true }).click();
  await expect(page.getByText("Created here")).toHaveCount(3, { timeout: 90_000 });
  await checkLook(page, "log");

  // And the other way round.
  await page.goto("/agent/new");
  await page.getByLabel("Project").selectOption("Internal operations");
  await page.getByLabel("Title").fill(`From here ${site}`);
  await page.getByRole("button", { name: "Create ticket" }).click();
  const panel = page.getByRole("region", { name: "Other systems" });
  await expect(panel.getByRole("link", { name: /DEMO-4/ })).toBeVisible({ timeout: 90_000 });
  await expect(panel.getByText(/^Synchronised/)).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: `Sync now with ${name}` }).click();
  await expect(panel.getByText(/^Synchronised/)).toBeVisible({ timeout: 90_000 });
  await checkLook(page, "linked ticket");

  // Other tests must not write there.
  await page.goto(`/admin/connections`);
  await page.getByRole("link", { name }).click();
  await page.getByRole("button", { name: "Pause", exact: true }).click();
  await expect(page.getByText("Paused").first()).toBeVisible();
});
