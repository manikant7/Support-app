import { createMemoryHistory } from "@tanstack/react-router";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import type { Schemas } from "../../api";
import { makeApp } from "../../app";

const admin = {
  id: "1",
  email: "mina@example.com",
  name: "Mina",
  role: "admin",
  is_active: true,
  all_projects: true,
  customer_org: null,
};

const settings: Schemas["MailboxIn"] = {
  address: "support@example.com",
  name: "Support",
  is_default: true,
  project: "SUP",
  accept_unknown: true,
  staff_can_reply: false,
  smtp_host: "smtp.example.com",
  smtp_port: 587,
  smtp_tls: "starttls",
  imap_host: "imap.example.com",
  imap_port: 993,
  imap_tls: "tls",
  imap_folder: "INBOX",
  sign_in: "password",
  username: "",
  tenant_id: "",
  client_id: "",
};

const mailbox = {
  ...settings,
  id: "m",
  has_secret: true,
  sending_checked_at: "2026-12-01T10:00:00Z",
  sending_error: null,
  receiving_checked_at: "2026-12-01T10:00:00Z",
  receiving_error: "imap.example.com: Invalid login",
};

const problem: Schemas["EmailProblem"] = {
  id: "p",
  direction: "outgoing",
  mailbox: "support@example.com",
  other: "lena@example.com",
  subject: "[SUP-1] Broken",
  reason: "mailbox full",
  created_at: "2026-12-01T10:00:00Z",
  next_attempt_at: null,
};

let answers: Record<string, (request: Request) => Response>;
let sent: { call: string; body: unknown }[];

beforeEach(() => {
  sent = [];
  answers = {
    "GET /api/v1/auth/me": () => Response.json(admin),
    "GET /api/v1/auth/options": () => Response.json({ oidc_name: null }),
    "GET /api/v1/auth/forgot-password": () => Response.json({ available: true }),
    "GET /api/v1/projects": () =>
      Response.json([{ key: "SUP", name: "Support", is_archived: false }]),
    "GET /api/v1/email/mailboxes": () => Response.json([mailbox]),
  };
  vi.stubGlobal("fetch", async (request: Request) => {
    const call = `${request.method} ${new URL(request.url).pathname}`;
    if (request.method !== "GET") {
      const body = await request.clone().text();
      sent.push({ call, body: body ? JSON.parse(body) : null });
    }
    return answers[call]?.(request) ?? Response.json([]);
  });
  vi.stubGlobal(
    "EventSource",
    class {
      close() {}
    },
  );
});

const open = (path: string) => render(makeApp(createMemoryHistory({ initialEntries: [path] })));
const click = async (name: string) => userEvent.click(await screen.findByRole("button", { name }));

test("a mailbox says whether it works", async () => {
  open("/admin/email");
  expect(await screen.findByText(/Sending: works/)).toBeVisible();
  expect(
    screen.getByText(/Receiving: does not work, imap.example.com: Invalid login/),
  ).toBeVisible();

  answers["POST /api/v1/email/mailboxes/m/check"] = () => {
    const fixed = { ...mailbox, receiving_error: null };
    answers["GET /api/v1/email/mailboxes"] = () => Response.json([fixed]);
    return Response.json(fixed);
  };
  await click("Test: support@example.com");
  expect(await screen.findByText("The test passed.")).toBeVisible();
  expect(await screen.findByText(/Receiving: works/)).toBeVisible();
});

test("editing keeps everything that was not changed, and the password", async () => {
  open("/admin/email");
  await click("Edit: support@example.com");
  const name = await screen.findByLabelText("Name of the sender");
  await userEvent.clear(name);
  await userEvent.type(name, "Help");
  await screen.findByRole("option", { name: "Support (SUP)" });
  expect(screen.getByLabelText("Password")).not.toBeRequired();
  await click("Save");

  await vi.waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toEqual({
    call: "PUT /api/v1/email/mailboxes/m",
    body: { ...settings, name: "Help", secret: null },
  });
});

test("a Microsoft 365 mailbox is added with what it needs", async () => {
  answers["POST /api/v1/email/mailboxes"] = () => Response.json({}, { status: 422 });
  open("/admin/email");
  await click("Add a mailbox");
  await userEvent.type(await screen.findByLabelText("Email address"), "help@example.com");
  await userEvent.type(screen.getByLabelText("Name of the sender"), "Help");
  await userEvent.selectOptions(screen.getByLabelText("Method"), "Microsoft 365");
  await userEvent.type(screen.getByLabelText("Directory (tenant) ID"), "t");
  await userEvent.type(screen.getByLabelText("Application (client) ID"), "c");
  await userEvent.type(screen.getByLabelText("Client secret (value)"), "s3cret");
  const sending = within(screen.getByRole("group", { name: "Sending" }));
  await userEvent.type(sending.getByLabelText("Server"), "smtp.office365.com");
  const receiving = within(screen.getByRole("group", { name: "Receiving" }));
  expect(receiving.getByLabelText("Project for new tickets")).not.toBeRequired();
  await userEvent.type(receiving.getByLabelText("Server"), "outlook.office365.com");
  expect(receiving.getByLabelText("Project for new tickets")).toBeRequired();
  await screen.findByRole("option", { name: "Support (SUP)" });
  await userEvent.selectOptions(receiving.getByLabelText("Project for new tickets"), "SUP");
  await click("Save");

  expect(await screen.findByRole("alert")).toHaveTextContent("enter the password or key again");
  expect(sent[0]?.body).toMatchObject({
    sign_in: "microsoft",
    tenant_id: "t",
    client_id: "c",
    secret: "s3cret",
    smtp_host: "smtp.office365.com",
    imap_host: "outlook.office365.com",
    project: "SUP",
    is_default: false,
  });
});

test("an email that could not be sent can be tried again", async () => {
  answers["GET /api/v1/email/problems"] = () => Response.json([problem]);
  answers["POST /api/v1/email/problems/outgoing/p/retry"] = () => {
    answers["GET /api/v1/email/problems"] = () => Response.json([]);
    return new Response(null, { status: 204 });
  };
  open("/admin/email");
  expect(await screen.findByText("mailbox full")).toBeVisible();
  expect(screen.getByText(/To lena@example.com/)).toBeVisible();
  await click("Try again: [SUP-1] Broken");
  expect(await screen.findByText("All emails have been sent and read.")).toBeVisible();
});

test("someone who forgot their password can ask for a link", async () => {
  answers["GET /api/v1/auth/me"] = () => Response.json({}, { status: 401 });
  answers["POST /api/v1/auth/forgot-password"] = () => new Response(null, { status: 204 });
  open("/login");
  await userEvent.click(await screen.findByRole("link", { name: "Forgot your password?" }));
  await userEvent.type(await screen.findByLabelText("Email"), "lena@example.com");
  await click("Send a link");
  expect(await screen.findByText(/If this address has an account/)).toBeVisible();
  expect(sent[0]?.body).toEqual({ email: "lena@example.com" });
});

test("without a mail server, only administrators can help", async () => {
  answers["GET /api/v1/auth/me"] = () => Response.json({}, { status: 401 });
  answers["GET /api/v1/auth/forgot-password"] = () => Response.json({ available: false });
  open("/login");
  expect(await screen.findByText(/Ask an administrator/)).toBeVisible();
  expect(screen.queryByRole("link", { name: "Forgot your password?" })).toBeNull();
});

test("a password link can be emailed", async () => {
  answers["GET /api/v1/users"] = () => Response.json([{ ...admin, id: "2", name: "Ines" }]);
  answers["POST /api/v1/users/2/password-email"] = () => new Response(null, { status: 204 });
  open("/admin/people");
  await click("Create a password link: Ines");
  await click("Send a link by email");
  expect(await screen.findByText("A link is on its way to mina@example.com.")).toBeVisible();
  // Creating another one would end the one that was sent.
  expect(screen.queryByRole("button", { name: "Create a password link" })).toBeNull();
});
