import { AxeBuilder } from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

async function signIn(page: Page, name: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(`${name}@example.com`);
  await page.getByLabel("Password").fill("demo-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
}

async function createTicket(page: Page, title: string): Promise<string> {
  await page.goto("/agent/new");
  await page.getByLabel("Title").fill(title);
  await page.getByRole("button", { name: "Create ticket" }).click();
  await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
  return new URL(page.url()).pathname.split("/").at(-1) ?? "";
}

/** Checks what is on the screen, also on a phone. */
async function checkLook(page: Page, name: string) {
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 800 });
    const overflow = await page.evaluate(() =>
      Math.max(
        ...[document.documentElement, ...Array.from(document.querySelectorAll("dialog"))].map(
          (element) => element.scrollWidth - element.clientWidth,
        ),
      ),
    );
    expect(overflow, `${name} at ${width}px`).toBeLessThanOrEqual(0);
    const { violations } = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(
      violations.map(({ id, nodes }) => [id, nodes.map((node) => node.html)]),
      `${name} at ${width}px`,
    ).toEqual([]);
    await page.screenshot({ path: `results/screens/${name}-${width}.png`, fullPage: true });
  }
  await page.setViewportSize({ width: 1280, height: 800 });
}

test("a manager's rule acts on new tickets that match", async ({ page }) => {
  await signIn(page, "manager");
  const tried = await createTicket(page, "The label printer is jammed");

  await page.goto("/admin/projects/SUP?tab=automation");
  await expect(page.getByText("Close what has been resolved for a week")).toBeVisible();
  await page.getByRole("button", { name: "Add a rule" }).click();
  await page.getByLabel("Name").fill("Printers");
  await page.getByRole("button", { name: "Add a condition" }).click();
  const condition = page.getByRole("group", { name: "If" });
  await condition.getByLabel("Field").selectOption("Title");
  await condition.getByLabel("Value", { exact: true }).fill("printer");
  const then = page.getByRole("group", { name: "Then" });
  await then.getByLabel("Do this").selectOption("Set the priority");
  await then.getByLabel("Value").selectOption("High");
  await page.getByRole("button", { name: "Add an action" }).click();
  await then.getByLabel("Do this").nth(1).selectOption("Add an internal note");
  await then.getByLabel("Text").fill("Is {{ticket.key}} about the **old** printer?");

  await page.getByLabel("Key of a ticket").fill(tried);
  await page.getByRole("button", { name: "Try it" }).click();
  await expect(page.getByText(`Is ${tried} about the old printer?`)).toBeVisible();
  await checkLook(page, "rule-editor");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Saved.")).toBeVisible();
  await checkLook(page, "rules");

  const created = await createTicket(page, "Printer prints only every second page");
  await expect(page.getByText(`Is ${created} about the old printer?`)).toBeVisible();
  await expect(page.getByText("changed priority from Normal to High")).toBeVisible();

  // Trying has changed nothing, and the rule only concerns new tickets.
  await page.goto(`/agent/tickets/${tried}`);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("label printer");
  await expect(page.getByText(/about the old printer/)).toHaveCount(0);

  await page.goto("/admin/projects/SUP?tab=automation");
  await page.getByRole("button", { name: "Log of Printers" }).click();
  await expect(page.getByRole("dialog").getByRole("link", { name: created })).toBeVisible();
  await page.getByRole("button", { name: "Close", exact: true }).click();
  await page.getByRole("button", { name: "Delete Printers" }).click();
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(page.getByRole("button", { name: "Delete Printers" })).toBeHidden();
});

test("a canned reply is inserted with the keyboard", async ({ page }) => {
  await signIn(page, "agent");
  await createTicket(page, "Slow reports");
  const text = page.getByLabel("Reply to the customer");
  await text.fill("PS: thanks!");
  await text.press("Home");

  await page.getByRole("button", { name: "Insert a canned reply" }).press("Enter");
  await expect(page.getByRole("combobox", { name: "Search replies" })).toBeFocused();
  await expect(page.getByRole("option", { name: "Solved, please check" })).toBeVisible();
  await checkLook(page, "reply-picker");
  await page.keyboard.type("more details");
  await expect(page.getByRole("listbox").getByRole("option")).toHaveCount(1);
  await page.keyboard.press("Enter");

  await expect(text).toHaveValue(/^Hello Mina Park,[^]*Kind regards\nMina ParkPS: thanks!$/);
  await expect(text).toBeFocused();
  await page.keyboard.type(". ");
  await expect(text).toHaveValue(/Mina Park\. PS: thanks!$/);

  await page.goto("/agent/replies");
  await expect(page.getByText("Solved, please check")).toBeVisible();
  await expect(page.getByRole("button", { name: "Edit Solved, please check" })).toBeHidden();
  await checkLook(page, "replies");
});

test("an administrator sees what became of a webhook", async ({ page }) => {
  await signIn(page, "admin");
  await page.goto("/admin/webhooks");
  await page.getByRole("button", { name: "Add a webhook" }).click();
  await page.getByLabel("Name").fill("Forbidden");
  // Never contacted, because it is the address of cloud metadata.
  await page.getByLabel("Address").fill("http://169.254.169.254/");
  await page.getByLabel("A ticket is changed").uncheck();
  await checkLook(page, "webhook-dialog");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByLabel("Secret", { exact: true })).toHaveValue(/^whsec_/);
  await page.getByRole("button", { name: "Close", exact: true }).click();

  await page.getByRole("button", { name: "Send test: Forbidden" }).click();
  await expect(page.getByText("This address is not allowed.")).toBeVisible();
  await checkLook(page, "webhook-deliveries");
  await page.getByRole("button", { name: "Close", exact: true }).click();
  await checkLook(page, "webhooks");

  await page.getByRole("button", { name: "Delete Forbidden" }).click();
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(page.getByRole("button", { name: "Delete Forbidden" })).toBeHidden();
});
