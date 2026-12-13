import { AxeBuilder } from "@axe-core/playwright";
import { expect, test as base, type Browser, type Page } from "@playwright/test";

const PASSWORD = "demo-password";

async function signIn(page: Page, name: string, password = PASSWORD) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(`${name}@example.com`);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
}

/** A separate browser profile, signed in as someone else. */
async function secondUser(browser: Browser, name: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await signIn(page, name);
  return page;
}

async function createTicket(page: Page, title: string): Promise<string> {
  await page.goto("/agent/new");
  await page.getByLabel("Title").fill(title);
  await page.getByRole("button", { name: "Create ticket" }).click();
  await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
  return new URL(page.url()).pathname;
}

// Fails a test when the page logs an error, such as a blocked script or a crash.
const test = base.extend<{ noErrors: void }>({
  noErrors: [
    async ({ page }, use) => {
      const errors: string[] = [];
      page.on("pageerror", (error) => errors.push(error.message));
      page.on("console", (message) => {
        // Browsers log failed requests too, and those can be intended.
        if (message.type() === "error" && !message.text().startsWith("Failed to load resource")) {
          errors.push(message.text());
        }
      });
      await use();
      expect(errors).toEqual([]);
    },
    { auto: true },
  ],
});

test("two agents see each other's work without reloading", async ({ page, browser }) => {
  await signIn(page, "agent");
  const url = await createTicket(page, "Live updates");
  const other = await secondUser(browser, "agent2");
  await other.goto(url);

  await page.getByLabel("Reply to the customer").fill("We are **looking** into it.");
  await page.getByRole("button", { name: "Send reply" }).click();
  await expect(other.getByText("We are looking into it.")).toBeVisible();

  await other.getByLabel("Status").selectOption("Waiting");
  await expect(page.getByText("changed status from New to Waiting")).toBeVisible();
  await expect(page.getByLabel("Status")).toHaveValue("waiting");

  await page.goto("/agent?view=unassigned");
  const row = page.getByRole("row", { name: /Live updates/ });
  await expect(row).toBeVisible();
  await other.getByRole("button", { name: "Assign to me" }).click();
  await expect(row).toBeHidden();
});

test("editing at the same time never overwrites a colleague", async ({ page, browser }) => {
  await signIn(page, "agent");
  const url = await createTicket(page, "Conflict");
  const other = await secondUser(browser, "agent2");
  await other.goto(url);

  await page.getByRole("button", { name: "Edit title and description" }).click();
  await page.getByLabel("Title").fill("Mine");
  await other.getByLabel("Priority").selectOption("High");
  await expect(page.getByLabel("Priority")).toHaveValue("high");
  await page.getByRole("button", { name: "Save" }).click();

  await expect(page.getByRole("alert")).toContainText("Someone else changed this ticket");
  await expect(page.getByLabel("Title")).toHaveValue("Mine");
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Conflict" })).toBeVisible();
});

test("a ticket for a new customer, with a note and a file", async ({ page }) => {
  await signIn(page, "agent");
  await page.goto("/agent/new");
  await page.getByRole("button", { name: "Add a customer" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name").fill("Nora New");
  await dialog.getByLabel("Email").fill("nora@example.com");
  await dialog.getByLabel("Customer").selectOption("Northwind Foods");
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(page.getByLabel("Requester")).toHaveValue("Nora New <nora@example.com>");
  await page.getByLabel("Title").fill("Barcode scanner E-7741");
  await page.getByRole("button", { name: "Create ticket" }).click();
  await expect(page.getByLabel("Details").getByText("Northwind Foods")).toBeVisible();

  await page.getByLabel("Internal note").check();
  await page.getByLabel(/Note for your colleagues/).fill("Known problem");
  await page.getByLabel("Attach files").setInputFiles({
    name: "log Ünï.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("scanner log"),
  });
  await page.getByRole("button", { name: "Add note" }).click();
  await expect(page.getByRole("listitem").filter({ hasText: "Known problem" })).toContainText(
    "Internal note",
  );
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("link", { name: /log Ünï.txt/ }).click(),
  ]);
  expect(download.suggestedFilename()).toBe("log Ünï.txt");

  await page.getByRole("link", { name: "All tickets" }).click();
  await page.getByLabel("Search tickets").fill("e-7741");
  await expect(page.getByRole("row")).toHaveCount(2); // with the headings
  await page.getByRole("link", { name: "Barcode scanner E-7741" }).click();
  await page.goBack();
  await expect(page.getByLabel("Search tickets")).toHaveValue("e-7741");
});

test("filters work together", async ({ page }) => {
  await signIn(page, "agent");
  await page.getByLabel("Priority").selectOption("Urgent");
  await expect(page.getByRole("row")).toHaveCount(2);
  await expect(page.getByRole("link", { name: /Checkout returns error 502/ })).toBeVisible();
  await page.getByRole("link", { name: "Resolved and closed" }).click();
  await expect(page.getByText("No tickets match.")).toBeVisible();
  await expect(page.getByLabel("Priority")).toHaveValue("urgent");
});

test("an administrator sets up a project, a team and a colleague", async ({ page, browser }) => {
  await signIn(page, "admin");
  await page.getByRole("link", { name: "Administration" }).click();
  await page.getByRole("button", { name: "Add a project" }).click();
  await page.getByLabel("Name").fill("Warehouse");
  await page.getByLabel("Key", { exact: true }).fill("wms");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Warehouse (WMS)")).toBeVisible();

  await page.getByRole("link", { name: "People" }).click();
  await page.getByRole("button", { name: "Add a person" }).click();
  await page.getByLabel("Name").fill("Sam Stone");
  await page.getByLabel("Email").fill("sam@example.com");
  await page.getByLabel("Role").selectOption("Agent");
  await page.getByRole("button", { name: "Save" }).click();
  await page.getByRole("button", { name: "Create a password link: Sam Stone" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Create a password link" }).click();
  const link = await page.getByLabel("Link", { exact: true }).inputValue();
  await page.getByRole("button", { name: "Close" }).click();

  await page.getByRole("link", { name: "Teams" }).click();
  await page.getByRole("button", { name: "Edit Application support" }).click();
  await page.getByRole("checkbox", { name: "Sam Stone" }).check();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Jonas Weber, Mina Park, Sam Stone")).toBeVisible();

  const sam = await (await browser.newContext()).newPage();
  await sam.goto(link);
  await sam.getByLabel("New password", { exact: true }).fill("sams own password");
  await sam.getByLabel("Repeat the new password").fill("sams own password");
  await sam.getByRole("button", { name: "Save" }).click();
  await expect(sam.getByText("Your password is set.")).toBeVisible();
  await signIn(sam, "sam", "sams own password");
  await expect(sam.getByRole("link", { name: "Administration" })).toBeHidden();
});

test("single sign-on returns to the requested page", async ({ page }) => {
  await page.goto("/agent/tickets/SUP-1");
  await page.getByRole("link", { name: "Continue with Dex" }).click();
  await page.locator("input[name=login]").fill("agent2@example.com");
  await page.locator("input[name=password]").fill("password");
  await page.locator("button[type=submit]").click();
  await expect(page).toHaveURL(/\/agent\/tickets\/SUP-1$/);
  await expect(page.getByRole("link", { name: /your account/ })).toHaveText("Jonas Weber");
});

test("signing out, and a session that ended elsewhere", async ({ page }) => {
  await signIn(page, "agent");
  await page.context().clearCookies();
  // The page may notice by itself first, when live updates connect.
  await page
    .getByLabel("Priority")
    .selectOption("Low", { timeout: 5_000 })
    .catch(() => undefined);
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();

  await signIn(page, "agent");
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await page.goto("/agent");
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
});

for (const colorScheme of ["light", "dark"] as const) {
  test(`pages are accessible and fit a phone (${colorScheme})`, async ({ page }) => {
    await page.emulateMedia({ colorScheme });
    const check = async (path: string, heading: string | RegExp) => {
      await page.goto(path);
      await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
      // Wait for the content, not just the heading.
      await expect(page.getByRole("status")).toHaveCount(0);
      for (const width of [1280, 375]) {
        await page.setViewportSize({ width, height: 800 });
        const overflow = await page.evaluate(
          () => document.documentElement.scrollWidth - window.innerWidth,
        );
        expect(overflow, `${path} at ${width}px`).toBeLessThanOrEqual(0);
        const { violations } = await new AxeBuilder({ page })
          .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
          .analyze();
        expect(
          violations.map(({ id, nodes }) => [id, nodes.map((node) => node.html)]),
          `${path} at ${width}px`,
        ).toEqual([]);
        const name = `${path.replaceAll("/", "_")}-${width}-${colorScheme}`;
        await page.screenshot({ path: `results/screens/${name}.png`, fullPage: true });
      }
    };

    await check("/login", "Sign in");
    await page.setViewportSize({ width: 1280, height: 800 });
    await signIn(page, "admin");
    await check("/agent", "Tickets");
    await check("/agent/tickets/SUP-1", /Checkout/);
    await check("/agent/new", "New ticket");
    await check("/account", "Your account");
    await check("/admin/people", "People");
    await check("/admin/projects", "Projects");
    await check("/admin/status", "System status");
  });
}
