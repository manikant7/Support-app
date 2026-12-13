import { createMemoryHistory } from "@tanstack/react-router";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { makeApp } from "../../app";
import { fakeServer } from "../../fake-server";
import type { Schemas } from "../../api";

const webhook: Schemas["WebhookOut"] = {
  id: "w",
  name: "Chat",
  url: "https://chat.example/hook",
  events: ["ticket.created"],
  projects: ["SUP"],
  include_internal: false,
  is_active: true,
  disabled_reason: null,
  failing_since: null,
  created_at: "2026-06-15T12:00:00Z",
};
const delivery: Schemas["DeliveryOut"] = {
  id: "d",
  event_id: "e",
  event: "ticket.created",
  ticket_key: "SUP-1",
  state: "failed",
  attempts: 1,
  next_attempt_at: null,
  attempted_at: "2026-06-15T12:00:00Z",
  duration_ms: 12,
  status_code: 400,
  error: "status",
  detail: "<b>no such channel</b>",
  created_at: "2026-06-15T12:00:00Z",
};
const projects = [
  { key: "SUP", name: "Support" },
  { key: "OPS", name: "Operations" },
];

const open = () => render(makeApp(createMemoryHistory({ initialEntries: ["/admin/webhooks"] })));

const press = async (name: string) => userEvent.click(await screen.findByRole("button", { name }));

test("the secret of a new webhook is shown once, and internal notes are left out", async () => {
  const { sent } = fakeServer("admin", {
    "GET /api/v1/projects": projects,
    "POST /api/v1/webhooks": { webhook, secret: "whsec_abc" },
  });
  open();
  await press("Add a webhook");
  await userEvent.type(screen.getByLabelText("Name"), "Chat");
  await userEvent.type(screen.getByLabelText("Address"), "https://chat.example/hook");
  await userEvent.click(screen.getByLabelText("Someone replies"));
  await press("Save");

  expect(await screen.findByLabelText("Secret")).toHaveValue("whsec_abc");
  expect(sent).toEqual([
    {
      call: "POST /api/v1/webhooks",
      body: {
        name: "Chat",
        url: "https://chat.example/hook",
        events: ["ticket.created", "ticket.changed", "attachment.created"],
        projects: [],
        include_internal: false,
        is_active: true,
      },
    },
  ]);
  await press("Close");
  expect(screen.queryByDisplayValue("whsec_abc")).toBeNull();
});

test("removing the last project does not silently mean all projects", async () => {
  fakeServer("admin", { "GET /api/v1/projects": projects, "GET /api/v1/webhooks": [webhook] });
  open();
  await press("Edit Chat");
  const save = screen.getByRole("button", { name: "Save" });
  await userEvent.click(screen.getByLabelText("Support (SUP)"));
  expect(save).toBeDisabled();
  await userEvent.click(screen.getByLabelText("Operations (OPS)"));
  expect(save).toBeEnabled();
  await userEvent.click(screen.getByLabelText("A ticket is created"));
  expect(save).toBeDisabled();
});

test("a missing key on the server is explained", async () => {
  fakeServer("admin", {
    "GET /api/v1/webhooks": [webhook],
    "POST /api/v1/webhooks/w/secret": () => Response.json({}, { status: 409 }),
  });
  open();
  await press("New secret for Chat");
  await press("New secret");
  expect(await screen.findByRole("alert")).toHaveTextContent("SUPPORTAPP_SECRET_KEY");
});

test("problems are visible in the list", async () => {
  fakeServer("admin", {
    "GET /api/v1/webhooks": [
      { ...webhook, name: "A", failing_since: "2026-06-15T12:00:00Z" },
      { ...webhook, id: "x", name: "B", is_active: false, disabled_reason: "failing" },
      { ...webhook, id: "y", name: "C", is_active: false },
    ],
  });
  open();
  const [a, b, c] = await screen.findAllByRole("listitem");
  expect(a).toHaveTextContent("Failing since");
  expect(b).toHaveTextContent("Switched off, because nothing could be delivered for days.");
  expect(c).toHaveTextContent("Switched off");
});

test("a test opens the deliveries, and a failed one can be sent again", async () => {
  const { answers, sent } = fakeServer("admin", {
    "GET /api/v1/webhooks": [webhook],
    "POST /api/v1/webhooks/w/test": delivery,
    "POST /api/v1/webhook-deliveries/d/send": delivery,
    "GET /api/v1/webhooks/w/deliveries": [delivery],
  });
  open();
  await press("Send a test to Chat");
  const dialog = within(await screen.findByRole("dialog", { name: "Deliveries to Chat" }));
  expect(await dialog.findByText("The answer was not a success.")).toBeVisible();
  expect(dialog.getByText("<b>no such channel</b>")).toBeInTheDocument();

  answers["GET /api/v1/webhooks/w/deliveries"] = [
    { ...delivery, state: "delivered", error: null, status_code: 200 },
  ];
  await userEvent.click(dialog.getByRole("button", { name: "Send ticket.created SUP-1 again" }));
  expect(await dialog.findByText("Delivered")).toBeVisible();
  expect(sent.map(({ call }) => call)).toEqual([
    "POST /api/v1/webhooks/w/test",
    "POST /api/v1/webhook-deliveries/d/send",
  ]);
});

test("managers cannot open the page", async () => {
  fakeServer("manager", {});
  open();
  expect(await screen.findByRole("heading", { level: 1 })).not.toHaveTextContent("Webhooks");
});
