import { AxeBuilder } from "@axe-core/playwright";
import { expect, test, type Browser, type Page } from "@playwright/test";

async function signIn(page: Page, name: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(`${name}@example.com`);
  await page.getByLabel("Password").fill("demo-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
}

async function secondUser(browser: Browser, name: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await signIn(page, name);
  return page;
}

const bell = (page: Page) => page.getByRole("banner").getByRole("link", { name: /^Notifications/ });

test("a colleague who is mentioned sees it at once", async ({ page, browser }) => {
  await signIn(page, "agent");
  const other = await secondUser(browser, "agent2");
  // Other tests may have caused some.
  const counted = await other.request.get("/api/v1/notifications/unread");
  const { unread } = (await counted.json()) as { unread: number };

  await page.goto("/agent/new");
  await page.getByLabel("Title").fill("Who knows about label printers?");
  await page.getByRole("button", { name: "Create ticket" }).click();
  await page.getByLabel("Internal note").check();
  const note = page.getByLabel(/Note for your colleagues/);
  await note.pressSequentially("Hi @jon");
  const list = page.getByRole("listbox", { name: "People to mention" });
  await expect(list.getByRole("option", { name: /Jonas Weber/ })).toBeVisible();
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 800 });
    const { violations } = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(violations.map(({ id }) => id)).toEqual([]);
  }
  await page.setViewportSize({ width: 1280, height: 800 });
  await note.press("Enter");
  await expect(note).toHaveValue("Hi @Jonas Weber ");
  await note.pressSequentially("can you look?");
  await note.press("Control+Enter");
  await expect(page.getByRole("listitem").filter({ hasText: "can you look?" })).toContainText(
    "@Jonas Weber",
  );

  // Without reloading.
  await expect(bell(other)).toHaveAccessibleName(`Notifications, ${unread + 1} unread`);
  await bell(other).click();
  await other
    .getByRole("link", { name: "Mina Park mentioned you: Who knows about label printers?" })
    .click();
  const comment = other.getByRole("listitem").filter({ hasText: "can you look?" });
  await expect(comment).toBeFocused();
  await expect(comment).toBeInViewport();
  await expect(other.getByRole("button", { name: "Stop following" })).toBeVisible();
  await expect(bell(other)).toHaveAccessibleName(
    unread === 0 ? "Notifications" : `Notifications, ${unread} unread`,
  );
});

test("customers are only offered people they have met on the ticket", async ({ page, browser }) => {
  await signIn(page, "lena");
  await page.goto("/portal/new");
  await page.getByLabel("Subject").fill("A question about invoices");
  await page.getByRole("button", { name: "Send request" }).click();
  await expect(page.getByText("We have received your request.")).toBeVisible();
  const message = page.getByLabel("Your message");
  const options = page.getByRole("listbox", { name: "People to mention" }).getByRole("option");
  const answered = page.waitForResponse(/mentionable/);
  await message.pressSequentially("@min");
  await answered;
  await expect(options).toHaveCount(0);

  const agent = await secondUser(browser, "agent");
  await agent.goto(page.url().replace("/portal/requests/", "/agent/tickets/"));
  await agent.getByLabel("Reply to the customer").fill("Which invoice?");
  await agent.getByRole("button", { name: "Send reply" }).click();
  await expect(agent.getByText("Which invoice?")).toBeVisible();

  await page.reload();
  await expect(page.getByText("Which invoice?")).toBeVisible();
  await message.pressSequentially("@min");
  await expect(options).toHaveText(["Mina Park"]);
});
