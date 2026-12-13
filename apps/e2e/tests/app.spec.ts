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
  await expect(page.getByLabel("Status").locator("option:checked")).toHaveText("Waiting");

  await page.goto("/agent?view=unassigned");
  const row = page.getByRole("row", { name: /Live updates/ });
  await expect(row).toBeVisible();
  await other.getByRole("button", { name: "Assign to me" }).click();
  await expect(row).toBeHidden();
});

test("a customer's request pauses while waiting and resumes when they reply", async ({
  page,
  browser,
}) => {
  await signIn(page, "lena");
  await page.getByRole("link", { name: "Report a problem" }).click();
  await page.getByLabel("Subject").fill("The invoice export is empty");
  await expect(page.getByRole("link", { name: /Export invoices as a CSV file/ })).toBeVisible();
  await expect(page.getByText("Checkout errors")).toBeHidden(); // only for staff
  await page.getByLabel("System (optional)").selectOption("Reports");
  await page.getByLabel("People affected").fill("12");
  await page.getByLabel("Attach files").setInputFiles({
    name: "export.csv",
    mimeType: "text/csv",
    buffer: Buffer.from("a;b"),
  });
  await page.getByRole("button", { name: "Send request" }).click();
  await expect(page.getByText("We have received your request.")).toBeVisible();
  await expect(page.getByRole("link", { name: /export.csv/ })).toBeVisible();
  const key = new URL(page.url()).pathname.split("/").at(-1);

  const agent = await secondUser(browser, "agent");
  await agent.goto(`/agent/tickets/${key}`);
  const details = agent.getByLabel("Details");
  await expect(details.getByText("Reports")).toBeVisible();
  const timer = (name: string) =>
    details
      .locator("div")
      .filter({ has: agent.getByText(name, { exact: true }) })
      .locator("dd");
  await expect(timer("Resolution").last()).toHaveText(/^Due /);
  await agent.getByLabel("Internal note").check();
  await agent.getByLabel(/Note for your colleagues/).fill("Looks like a user error");
  await agent.getByRole("button", { name: "Add note" }).click();
  await expect(agent.getByText("Looks like a user error")).toBeVisible();
  await expect(timer("First response").last()).toHaveText(/^Due /);
  await agent.getByRole("radio", { name: "Reply" }).check();
  await agent.getByLabel("Reply to the customer").fill("Which months did you choose?");
  await agent.getByRole("button", { name: "Send reply" }).click();
  await expect(timer("First response").last()).toHaveText("Met");
  await agent.getByLabel("Status").selectOption("Waiting");
  await expect(timer("Resolution").last()).toHaveText(/^Paused with .* left$/);

  await page.reload();
  await expect(page.getByText("We are waiting for an answer.")).toBeVisible();
  await expect(page.getByText("Looks like a user error")).toBeHidden();
  await page.getByLabel("Your message").fill("January to March");
  await page.getByRole("button", { name: "Send reply" }).click();
  await expect(page.getByText("We are working on it.")).toBeVisible();

  await expect(agent.getByText("January to March")).toBeVisible();
  await expect(agent.getByLabel("Status").locator("option:checked")).toHaveText("Open");
  await expect(timer("Resolution").last()).toHaveText(/^Due /);

  await agent.getByLabel("Status").selectOption("Closed");
  await page.getByRole("link", { name: "My requests" }).first().click();
  await page.getByRole("link", { name: "Resolved and closed" }).click();
  await page.getByRole("link", { name: "The invoice export is empty" }).click();
  await expect(page.getByText("This request is closed.")).toBeVisible();
  await expect(page.getByLabel("Your message")).toBeHidden();
});

test("a manager shapes a project, and staff use it", async ({ page, browser }) => {
  await signIn(page, "manager");
  await page.getByRole("link", { name: "Administration" }).click();
  await page.getByRole("button", { name: "Add a project" }).click();
  await page.getByLabel("Name").fill("Facilities");
  await page.getByLabel("Key", { exact: true }).fill("fac");
  await page.getByRole("button", { name: "Save" }).click();
  await page.getByRole("link", { name: "Settings of Facilities" }).click();
  const save = async () => {
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByText("Saved.")).toBeVisible();
  };

  await page.getByRole("button", { name: "Add a status" }).click();
  await page.getByLabel("Name").last().fill("With supplier");
  await page.getByLabel("Meaning").last().selectOption({ label: "Waiting (time stands still)" });
  await page.getByLabel("Only allow certain changes of status").check();
  const next = page.getByRole("group", { name: "From New, tickets can go to" });
  await next.getByLabel("With supplier").check();
  await save();

  await page.getByRole("link", { name: "Fields" }).click();
  await page.getByRole("button", { name: "Add a field" }).click();
  await page.getByLabel("Name").fill("Building");
  await page.getByLabel("Kind").selectOption("List of choices");
  await page.getByLabel("Choices, one per line").fill("North\nSouth");
  await page.getByLabel("Must be filled in").check();
  await save();

  await page.getByRole("link", { name: "Calendars" }).click();
  await page.getByRole("button", { name: "Add a calendar" }).click();
  await page.getByLabel("Name").fill("Always");
  await page.getByLabel("Time zone").selectOption("Asia/Tokyo");
  for (const day of ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]) {
    await page.getByLabel(`${day}: from`).fill("00:00");
    await page.getByLabel(`${day}: to`).fill("00:00");
  }
  for (const day of ["Saturday", "Sunday"]) {
    await page.getByRole("button", { name: `Add hours on ${day}` }).click();
    await page.getByLabel(`${day}: from`).fill("00:00");
    await page.getByLabel(`${day}: to`).fill("00:00");
  }
  await page.getByLabel("Date").fill("2031-01-01");
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Asia/Tokyo · 1 holiday")).toBeVisible();

  await page.getByRole("link", { name: "Projects" }).click();
  await page.getByRole("link", { name: "Settings of Facilities" }).click();
  await page.getByRole("link", { name: "Service levels" }).click();
  await page.getByRole("button", { name: "Add service levels" }).click();
  await page.getByLabel("Calendar", { exact: true }).selectOption("Always");
  await page.getByLabel("High: Resolution").fill("soon");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("alert")).toContainText("“soon” is not a duration");
  await page.getByLabel("High: Resolution").fill("90m");
  await save();
  await expect(page.getByLabel("High: Resolution")).toHaveValue("1h 30m");

  await page.getByRole("link", { name: "Catalogue" }).last().click();
  await page.getByRole("button", { name: "Add to the catalogue" }).click();
  await page.getByLabel("Name").fill("Repair something");
  await page.getByRole("checkbox", { name: "Building" }).check();
  await page.getByLabel("Priority").selectOption("High");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Repair something")).toBeVisible();

  const agent = await secondUser(browser, "agent2");
  await agent.getByRole("link", { name: "Catalogue" }).click();
  await agent.getByRole("link", { name: "Repair something" }).click();
  await agent.getByLabel("Subject").fill("The door squeaks");
  await agent.getByLabel("Building").selectOption("South");
  await agent.getByRole("button", { name: "Send request" }).click();
  await expect(agent.getByText(/^Due in 1 hour$/)).toBeVisible();
  await expect(agent.getByLabel("Status").locator("option")).toHaveText(["New", "With supplier"]);
  await agent.getByLabel("Status").selectOption("With supplier");
  await expect(agent.getByText(/^Paused with 1h (30|29)m left$/)).toBeVisible();
  await agent.getByLabel("Impact").selectOption("Low");
  await agent.getByLabel("Urgency").selectOption("Low");
  await expect(agent.getByLabel("Priority")).toBeDisabled();
  await expect(agent.getByLabel("Priority")).toHaveValue("low");
  await agent.getByRole("button", { name: "Edit fields" }).click();
  await agent.getByLabel("Building").selectOption("North");
  await agent.getByRole("button", { name: "Save" }).click();
  await expect(agent.getByText("changed Building from South to North")).toBeVisible();
});

test("staff can be limited to some projects", async ({ page, browser }) => {
  await signIn(page, "ops");
  await page.getByRole("link", { name: "All tickets" }).click();
  await expect(page.getByLabel("Project").locator("option")).toHaveText([
    "Any",
    "Internal operations",
  ]);
  await expect(page.getByText("Checkout returns error 502")).toBeHidden();
  await page.goto("/agent/tickets/SUP-1");
  await expect(page.getByText("This ticket does not exist.")).toBeVisible();

  const admin = await secondUser(browser, "admin");
  await admin.goto("/admin/people");
  await admin.getByRole("button", { name: "Edit Ines Duarte" }).click();
  await expect(admin.getByRole("radio", { name: "Only these" })).toBeChecked();
  await expect(admin.getByRole("checkbox", { name: /OPS/ })).toBeChecked();
  await admin.getByRole("checkbox", { name: /SUP/ }).check();
  await admin.getByRole("button", { name: "Save" }).click();
  await expect(admin.getByRole("dialog")).toBeHidden();
  await page.reload();
  await expect(page.getByRole("heading", { name: /Checkout returns/ })).toBeVisible();

  await admin.getByRole("button", { name: "Edit Ines Duarte" }).click();
  await admin.getByRole("checkbox", { name: /SUP/ }).uncheck();
  await admin.getByRole("button", { name: "Save" }).click();
  await expect(admin.getByRole("dialog")).toBeHidden();
});

test("an article goes from draft to customers", async ({ page, browser }) => {
  await signIn(page, "agent");
  await page.getByRole("link", { name: "Knowledge base" }).click();
  await page.getByRole("link", { name: "Write an article" }).click();
  await page.getByLabel("Title").fill("Connect a label printer");
  await page.getByLabel("Text").fill("1. Plug it in.");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("heading", { name: "Connect a label printer" })).toBeVisible();
  const url = page.url();

  const customer = await secondUser(browser, "omar");
  await customer.goto(url);
  await expect(customer.getByText("This article does not exist.")).toBeVisible();

  await page.getByRole("button", { name: "Edit" }).click();
  await page.getByLabel("Text").fill("1. Plug it in.\n2. Print a test page.");
  await page.getByLabel("Who can read it").selectOption("Staff and customers");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Print a test page.")).toBeVisible();
  await page.getByRole("button", { name: "Versions" }).click();
  await expect(page.getByText(/Version \d by Mina Park/)).toHaveCount(2);

  await customer.goto("/portal");
  await customer.getByRole("searchbox").fill("printers");
  await customer.getByRole("button", { name: "Search" }).click();
  await customer.getByRole("link", { name: "Connect a label printer" }).click();
  await expect(customer.getByText("Print a test page.")).toBeVisible();
  await expect(customer.getByRole("button", { name: "Edit" })).toBeHidden();
  await customer.goBack();
  await expect(customer.getByRole("searchbox")).toHaveValue("printers");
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

test("help opens beside what is being written, and leads to the right place", async ({ page }) => {
  await signIn(page, "agent");
  await page.goto("/agent/tickets/SUP-1");
  const reply = page.getByLabel("Reply to the customer");
  await reply.fill("Not finished");

  const opened = page.waitForEvent("popup");
  await page.getByRole("link", { name: /^Help/ }).click();
  const help = await opened;
  await expect(help.getByRole("heading", { level: 1, name: "Help" })).toBeVisible();
  await expect(reply).toHaveValue("Not finished");

  await help.getByRole("link", { name: "Set up email" }).click();
  const place = help.getByRole("heading", { name: "Set up email" });
  await expect(place).toBeInViewport();
  await expect(place).toBeFocused();
  // Links between guides, and the start of the new one.
  await help.getByRole("article").getByRole("link", { name: "Connect Jira Cloud" }).click();
  await expect(
    help.getByRole("heading", { level: 1, name: "Connect Jira Cloud" }),
  ).toBeInViewport();
  await help.goBack();
  await expect(place).toBeInViewport();

  // An address with a place in it also works when it is opened directly.
  await help.goto("/help/jira#comments");
  await expect(help.getByRole("heading", { name: "Comments", exact: true })).toBeInViewport();
  const contents = help.getByRole("navigation", { name: "Contents" });
  await contents.getByRole("link", { name: "Limits" }).click();
  await expect(help.getByRole("heading", { name: "Limits" })).toBeInViewport();
  await expect(contents.getByRole("link", { name: "Limits" })).toBeInViewport();
});

for (const colorScheme of ["light", "dark"] as const) {
  test(`pages are accessible and fit a phone (${colorScheme})`, async ({ page }) => {
    test.slow(); // Many pages.
    await page.emulateMedia({ colorScheme });
    /** Opens a page, or checks what is on the screen already if `path` is null. */
    const check = async (path: string | null, heading: string | RegExp, label = path) => {
      if (path) await page.goto(path);
      await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
      // Wait for the content, not just the heading.
      await expect(page.getByText("Loading…", { exact: true })).toHaveCount(0);
      for (const width of [1280, 375]) {
        await page.setViewportSize({ width, height: 800 });
        const overflow = await page.evaluate(() =>
          Math.max(
            ...[document.documentElement, ...Array.from(document.querySelectorAll("dialog"))].map(
              (element) => element.scrollWidth - element.clientWidth,
            ),
          ),
        );
        expect(overflow, `${label} at ${width}px`).toBeLessThanOrEqual(0);
        const { violations } = await new AxeBuilder({ page })
          .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
          .analyze();
        expect(
          violations.map(({ id, nodes }) => [id, nodes.map((node) => node.html)]),
          `${label} at ${width}px`,
        ).toEqual([]);
        const name = `${(label ?? "").replaceAll(/[/?=]/g, "_")}-${width}-${colorScheme}`;
        await page.screenshot({ path: `results/screens/${name}.png`, fullPage: true });
      }
    };

    await check("/login", "Sign in");
    await check("/forgot-password", "Forgot your password?");
    await page.setViewportSize({ width: 1280, height: 800 });
    await signIn(page, "admin");
    await check("/agent", "Tickets");
    await check("/agent/tickets/SUP-1", /Checkout/);
    await check("/agent/new", "New ticket");
    await check("/account", "Your account");
    await check("/notifications", "Notifications");
    await check("/agent/replies", "Canned replies");
    await check("/admin/people", "People");
    await check("/admin/projects", "Projects");
    for (const tab of ["workflow", "types", "fields", "sla", "catalog", "automation"]) {
      await check(`/admin/projects/SUP?tab=${tab}`, "Customer support");
    }
    await check("/admin/calendars", "Calendars");
    await page.getByRole("button", { name: "Edit Office hours" }).click();
    await check(null, "Calendars", "calendar-dialog");
    await page.goto("/admin/projects/SUP?tab=catalog");
    await page.getByRole("button", { name: "Edit Report a problem" }).click();
    await check(null, "Customer support", "catalog-dialog");
    await page.goto("/admin/people");
    await page.getByRole("button", { name: "Edit Ines Duarte" }).click();
    await check(null, "People", "person-dialog");
    await check("/admin/email", "Email");
    await page.getByRole("button", { name: "Edit: support@example.com" }).click();
    await check(null, "Email", "email-dialog");
    await check("/admin/webhooks", "Webhooks");
    await check("/admin/connections", "Connections");
    await check("/admin/status", "System status");
    await check("/articles/new", "Write an article");

    await page.setViewportSize({ width: 1280, height: 800 });
    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
    await signIn(page, "lena");
    await check("/portal", "How can we help?");
    await check("/portal/requests", "My requests");
    await check("/portal/requests/SUP-1", /Checkout/);
    await check("/portal/new", "Something else");
    await check("/help", "Help");
    await check("/help/user-guide", "User guide");
    await check("/help/jira", "Connect Jira Cloud");
    await check("/help/servicenow", "Connect ServiceNow");
    await check("/help/single-sign-on", "Single sign-on");
    await check("/articles", "Knowledge base");
    await page.getByRole("link", { name: "Reset your web shop password" }).click();
    await check(new URL(page.url()).pathname, /Reset/);
    await page.goto("/portal");
    await page.getByRole("link", { name: "Report a problem" }).click();
    await expect(page.getByLabel("Subject")).toBeVisible();
    await check(new URL(page.url()).pathname, "Report a problem");
  });
}
