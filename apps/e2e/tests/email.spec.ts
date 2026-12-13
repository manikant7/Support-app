import { expect, test, type Page } from "@playwright/test";
import { sendEmail } from "./smtp";

const MAILPIT = "http://mailpit:8025/api/v1";

interface Email {
  Subject: string;
  MessageID: string;
  Text: string;
}

async function signIn(page: Page, email: string, password: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
}

/** Waits for an email that was sent to someone. */
async function received(page: Page, to: string, text: string): Promise<Email> {
  let found: Email | undefined;
  await expect(async () => {
    const query = encodeURIComponent(`to:"${to}" "${text}"`);
    const list = await page.request.get(`${MAILPIT}/search?query=${query}`);
    const { messages } = (await list.json()) as { messages: { ID: string }[] };
    expect(messages).toHaveLength(1);
    const message = await page.request.get(`${MAILPIT}/message/${messages[0]!.ID}`);
    found = (await message.json()) as Email;
  }).toPass({ timeout: 90_000 });
  return found!;
}

test("an email becomes a ticket, and the replies stay on one thread", async ({ page, browser }) => {
  // New emails are fetched once a minute.
  test.setTimeout(360_000);
  const run = Date.now();
  const support = `help-${run}@example.com`;
  const customer = `nora-${run}@example.net`;
  const title = `The scanner is stuck ${run}`;
  const write = (headers: Record<string, string>, body: string) =>
    sendEmail({ host: "greenmail", port: 3025 }, customer, support, headers, body);

  await signIn(page, "admin@example.com", "demo-password");
  await page.goto("/admin/email");
  await page.getByRole("button", { name: "Add a mailbox" }).click();
  await page.getByLabel("Email address").fill(support);
  await page.getByLabel("Name of the sender").fill("Help desk");
  await page.getByLabel("Password", { exact: true }).fill("any-password");
  const sending = page.getByRole("group", { name: "Sending" });
  await sending.getByLabel("Server").fill("mailpit");
  await sending.getByLabel("Port").fill("1025");
  await sending.getByLabel("Encryption").selectOption("None");
  const receiving = page.getByRole("group", { name: "Receiving" });
  await receiving.getByLabel("Server").fill("greenmail");
  await receiving.getByLabel("Port").fill("3143");
  await receiving.getByLabel("Encryption").selectOption("None");
  await receiving.getByLabel("Project for new tickets").selectOption("SUP");
  await receiving.getByLabel("Accept email from people without an account").check();
  await page.getByRole("button", { name: "Save" }).click();
  await page.getByRole("button", { name: `Test: ${support}` }).click();
  await expect(page.getByText("The test passed.")).toBeVisible({ timeout: 30_000 });

  await write({ Subject: title, "Message-ID": `<${run}.1@example.net>` }, "It ate my contract.");
  const confirmation = await received(page, customer, "We have received your request");
  const key = /\[(SUP-\d+)\]/.exec(confirmation.Subject)?.[1];
  expect(confirmation.Subject).toBe(`[${key}] ${title}`);

  await page.goto(`/agent/tickets/${key}`);
  await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
  await expect(page.getByText("It ate my contract.")).toBeVisible();
  await page.getByLabel("Reply to the customer").fill("Please open the **back** cover.");
  await page.getByRole("button", { name: "Send reply" }).click();
  const reply = await received(page, customer, "cover");
  expect(reply.Subject).toBe(confirmation.Subject);

  await write(
    {
      // Without the key, so that only the thread can lead to the ticket.
      Subject: "Re: your answer",
      "Message-ID": `<${run}.2@example.net>`,
      "In-Reply-To": `<${reply.MessageID}>`,
    },
    "That worked, thank you!\n\nOn Monday, Help desk wrote:\n> Please open the back cover.",
  );
  // Without reloading the page.
  const answer = page.getByText("That worked, thank you!");
  await expect(answer).toBeVisible({ timeout: 90_000 });
  await expect(page.getByText("On Monday, Help desk wrote:")).toBeHidden();

  // The customer never had a password, and can get one to see the ticket here.
  const portal = await (await browser.newContext()).newPage();
  await portal.goto("/login");
  await portal.getByRole("link", { name: "Forgot your password?" }).click();
  await portal.getByLabel("Email").fill(customer);
  await portal.getByRole("button", { name: "Send a link" }).click();
  await expect(portal.getByText(/a link is on its way/)).toBeVisible();
  const email = await received(page, customer, "Choose a new password");
  const link = /http:\/\/\S+\/set-password#[\w-]+/.exec(email.Text)?.[0];
  await portal.goto(link!);
  await portal.getByLabel("New password", { exact: true }).fill("three plain words");
  await portal.getByLabel("Repeat the new password").fill("three plain words");
  await portal.getByRole("button", { name: "Save" }).click();
  await expect(portal.getByText("Your password is set.")).toBeVisible();
  await signIn(portal, customer, "three plain words");
  await portal.goto(`/portal/requests/${key}`);
  await expect(portal.getByText("That worked, thank you!")).toBeVisible();
});
