import { createMemoryHistory } from "@tanstack/react-router";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { makeApp } from "../../app";
import { fakeServer } from "../../fake-server";
import { readFields } from "./configSchema";
import type { Connection, Connector, MappingInfo, ProjectLink } from "./queries";

const connector: Connector = {
  kind: "acme",
  name: "Acme Desk",
  config_schema: {
    $defs: { Region: { enum: ["europe", "america"], title: "Region", type: "string" } },
    properties: {
      site: { title: "Site", description: "Its address.", type: "string" },
      region: { $ref: "#/$defs/Region", default: "america", title: "Where it is" },
      timeout: {
        anyOf: [{ type: "integer", minimum: 1 }, { type: "null" }],
        default: null,
        title: "Timeout",
      },
      compact: { default: true, title: "Compact", type: "boolean" },
      token: { format: "password", title: "Token", type: "string", writeOnly: true },
      hook: {
        anyOf: [{ format: "password", type: "string", writeOnly: true }, { type: "null" }],
        default: null,
        title: "Hook secret",
      },
    },
    required: ["site", "token"],
  },
  secret_fields: ["hook", "token"],
  webhooks: true,
  webhook_help: "Go to **Settings**.",
  internal_comments: true,
  attachments: true,
};

const link: ProjectLink = {
  id: "l1",
  connection_id: "c1",
  remote_scope: "desk",
  remote_name: "Their desk",
  project: { key: "SUP", name: "Support" },
  direction: "both",
  state: "draft",
  sync_comments: true,
  sync_attachments: true,
  send_internal: false,
  poll_minutes: 5,
  import_mode: "new",
  started_at: null,
  progress: { is_listed: false, found: 0, waiting: 0 },
};

const connection: Connection = {
  id: "c1",
  kind: "acme",
  connector: "Acme Desk",
  name: "Acme",
  config: { site: "https://acme.example", region: "europe", timeout: 5, compact: false },
  stored_secrets: ["hook", "token"],
  webhook_url: "https://support.example/hook",
  health: "ok",
  pause_reason: null,
  blocked_until: null,
  last_success_at: null,
  last_error_at: null,
  last_error: null,
  waiting: 0,
  problems: 0,
  conflicts: 0,
  links: [link],
};

const choices = (...names: string[]) => names.map((name) => ({ id: name.toLowerCase(), name }));

const info: MappingInfo = {
  local_fields: [
    { id: "title", name: null, kinds: ["text"], choices: [] },
    { id: "status", name: null, kinds: ["choice"], choices: choices("New", "Open", "Done") },
    { id: "priority", name: null, kinds: ["choice"], choices: choices("High", "Low") },
    { id: "custom:1", name: "Place", kinds: ["text"], choices: [] },
  ],
  remote_fields: [
    { id: "summary", name: "Summary", kind: "text", purpose: "title", writable: true, required: true, choices: [] },
    { id: "state", name: "State", kind: "choice", purpose: "status", writable: true, required: false, choices: choices("New", "Working") },
    { id: "level", name: "Level", kind: "choice", purpose: "priority", writable: false, required: false, choices: choices("High", "Low") },
    { id: "room", name: "Room", kind: "text", purpose: null, writable: true, required: false, choices: [] },
  ], // prettier-ignore
  mappings: [],
  suggestions: [
    { local_field: "title", remote_field: "summary", direction: "both", conflict: "newest" },
    {
      local_field: "status",
      remote_field: "state",
      direction: "both",
      conflict: "newest",
      to_local: { new: "new" },
      to_remote: { new: "new" },
    },
    {
      local_field: "priority",
      remote_field: "level",
      direction: "in",
      conflict: "newest",
      to_local: { high: "high", low: "low" },
      to_remote: { high: "high", low: "low" },
    },
  ],
  problem: null,
};

const answers = {
  "GET /api/v1/integrations/connectors": [connector],
  "GET /api/v1/integrations/connections": [connection],
  "GET /api/v1/integrations/connections/c1": connection,
  "GET /api/v1/integrations/links/l1": link,
  "GET /api/v1/integrations/links/l1/mapping": info,
};

const open = (path: string) => render(makeApp(createMemoryHistory({ initialEntries: [path] })));
const fields = (name: string) => within(screen.getByRole("region", { name }));

// Settings of a connector

test("the schema of every kind of setting is understood", () => {
  expect(readFields(connector).map(({ kind, required }) => [kind, required])).toEqual([
    ["text", true],
    ["select", false],
    ["number", false],
    ["boolean", false],
    ["secret", true],
    ["secret", false],
  ]);
});

test("a connection is added with a form that its connector describes", async () => {
  const { sent } = fakeServer("admin", {
    ...answers,
    "POST /api/v1/integrations/connections": connection,
  });
  open("/admin/connections");
  await userEvent.click(await screen.findByRole("button", { name: "Add a connection" }));
  await userEvent.type(await screen.findByLabelText("Name"), "Acme");
  await userEvent.type(screen.getByLabelText("Site"), "https://acme.example");
  expect(screen.getByLabelText("Where it is (optional)")).toHaveValue("america");
  expect(screen.getByLabelText("Compact")).toBeChecked();
  const token = screen.getByLabelText("Token");
  expect(token).toHaveAttribute("type", "password");
  expect(token).toBeRequired();
  await userEvent.type(token, "secret");
  await userEvent.type(screen.getByLabelText("Timeout (optional)"), "30");
  await userEvent.click(screen.getByRole("button", { name: "Save" }));

  expect(await screen.findByRole("heading", { level: 1, name: "Acme" })).toBeVisible();
  expect(sent[0]?.body).toEqual({
    kind: "acme",
    name: "Acme",
    config: {
      site: "https://acme.example",
      region: "america",
      timeout: 30,
      compact: true,
      token: "secret",
    },
  });
});

test("stored secrets are not shown, and stay if nothing is entered", async () => {
  const { sent, answers: all } = fakeServer("admin", {
    ...answers,
    "PATCH /api/v1/integrations/connections/c1": () =>
      Response.json({ detail: "enter the secrets again" }, { status: 409 }),
  });
  open("/admin/connections/c1");
  await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
  const token = await screen.findByLabelText("Token");
  expect(token).toHaveValue("");
  expect(token).not.toBeRequired();
  expect(token).toHaveAccessibleDescription(/Stored\./);
  await userEvent.click(
    screen.getByRole("checkbox", { name: "Remove the stored value of “Hook secret”" }),
  );
  await userEvent.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Enter the secrets again.");

  all["PATCH /api/v1/integrations/connections/c1"] = connection;
  await userEvent.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(sent[1]?.body).toEqual({
    name: "Acme",
    config: { site: "https://acme.example", region: "europe", timeout: 5, compact: false },
    clear_secrets: ["hook"],
  });
});

// Mapping

test("suggested fields are completed and saved", async () => {
  const { sent } = fakeServer("admin", {
    ...answers,
    "PUT /api/v1/integrations/links/l1/mapping": info,
  });
  open("/admin/connections/c1/links/l1");
  expect(await screen.findByText(/These are suggestions/)).toBeVisible();
  const status = fields("Status");
  // Every value without a counterpart is marked.
  expect(status.getByRole("group", { name: /From Acme 1 value is not mapped/ })).toBeVisible();
  const outgoing = within(status.getByRole("group", { name: /To Acme 2 values are not mapped/ }));
  expect(outgoing.getByLabelText("New")).toHaveValue("new");
  expect(outgoing.getByLabelText("Open")).toHaveDisplayValue("Not mapped");
  await userEvent.selectOptions(outgoing.getByLabelText("Open"), "Working");
  await userEvent.selectOptions(status.getByLabelText("Working"), "Open");
  await userEvent.selectOptions(status.getByLabelText("If both sides change it"), "Ask a person");
  expect(status.queryByText(/From Acme.*not mapped/)).toBeNull();
  expect(screen.getByText("Not saved yet.")).toBeVisible();

  await userEvent.click(screen.getByRole("button", { name: "Remove Title" }));
  await userEvent.click(screen.getByRole("button", { name: "Save fields" }));
  expect(await screen.findByText("Saved.")).toBeVisible();
  expect(sent[0]?.body).toEqual({
    mappings: [
      {
        local_field: "status",
        remote_field: "state",
        direction: "both",
        conflict: "ask",
        to_local: { new: "new", working: "open" },
        to_remote: { new: "new", open: "working" },
      },
      info.suggestions[2],
    ],
  });
});

test("a field that cannot be changed there only comes from there", async () => {
  fakeServer("admin", answers);
  open("/admin/connections/c1/links/l1");
  await screen.findByRole("button", { name: "Save fields" });
  const priority = fields("Priority");
  expect(priority.getByLabelText("Direction")).toBeDisabled();
  expect(priority.getByLabelText("Direction")).toHaveDisplayValue("Only from there to here");
  expect(priority.getByLabelText("Direction")).toHaveAccessibleDescription(
    /does not let this field be changed/,
  );
  expect(priority.queryByRole("group", { name: /To Acme/ })).toBeNull();
  expect(priority.queryByLabelText("If both sides change it")).toBeNull();
});

test("each remote field can be used once, and old values are left out", async () => {
  const old = {
    ...info.suggestions[1]!,
    to_local: { new: "new", removed: "open" },
    to_remote: { new: "removed" },
  };
  const { sent } = fakeServer("admin", {
    ...answers,
    "GET /api/v1/integrations/links/l1/mapping": {
      ...info,
      mappings: [info.suggestions[0], old],
      suggestions: [],
    },
    "PUT /api/v1/integrations/links/l1/mapping": info,
  });
  open("/admin/connections/c1/links/l1");
  await userEvent.selectOptions(await screen.findByLabelText("Add a field"), "Place");
  const place = fields("Place");
  expect(place.getByLabelText("Field in Acme")).toHaveDisplayValue("Room");
  expect(place.queryByRole("option", { name: "Summary" })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Save fields" }));
  expect(await screen.findByText("Saved.")).toBeVisible();
  const { mappings } = sent[0]?.body as { mappings: object[] };
  expect(mappings[1]).toMatchObject({ to_local: { new: "new" }, to_remote: {} });
  expect(mappings[2]).toMatchObject({ local_field: "custom:1", remote_field: "room" });
});

test("a preview is shown before the link is started", async () => {
  const { sent } = fakeServer("admin", {
    ...answers,
    "POST /api/v1/integrations/links/l1/preview": {
      found: 250,
      is_more: true,
      examples: [
        {
          remote_key: "ACME-1",
          remote_url: "javascript:alert(1)",
          values: [{ field: "title", name: null, value: "It smokes" }],
          problems: ["Status: “Odd” is not mapped"],
        },
      ],
      unmapped: [{ field: "status", name: null, to_local: ["Odd"], to_remote: ["Done"] }],
      missing_required: ["Category"],
      problem: null,
    },
    "POST /api/v1/integrations/links/l1/start": { ...link, state: "active" },
  });
  open("/admin/connections/c1/links/l1");
  await userEvent.click(await screen.findByRole("button", { name: "Show the preview" }));
  expect(await screen.findByText("There are more than 250 tickets in Acme.")).toBeVisible();
  expect(screen.getByText("It smokes")).toBeVisible();
  // An address that is not a web page is not a link.
  expect(screen.getByText("ACME-1").closest("a")).toBeNull();
  expect(screen.getByText(/these values from Acme have no counterpart here: Odd/)).toBeVisible();
  expect(screen.getByText(/unless these fields are mapped.*Category/)).toBeVisible();

  expect(screen.getByLabelText("Only those that are created from now on")).toBeChecked();
  expect(screen.getByText(/every new ticket in Support is also created in Acme/)).toBeVisible();
  await userEvent.click(screen.getByLabelText("Also existing ones that are not finished"));
  await userEvent.click(screen.getByRole("button", { name: "Start" }));
  await waitFor(() => expect(sent.at(-1)?.body).toEqual({ import_mode: "unfinished" }));
});

// On the page of a ticket

const ticketLink = {
  id: "e1",
  connection: "Acme",
  connector: "Acme Desk",
  remote_key: "ABC-12",
  remote_url: "https://acme.example/ABC-12",
  remote_requester: null,
  last_synced_at: new Date().toISOString(),
  is_waiting: false,
  is_paused: false,
  review: null,
  problems: ["Status: the workflow does not allow this"],
  conflicts: [
    {
      id: "k1",
      local_field: "title",
      label: "Title",
      local_text: "Ours",
      remote_text: "",
      choice: null,
      revision: 3,
      created_at: new Date().toISOString(),
    },
  ],
};

const ticket = {
  key: "SUP-1",
  title: "Broken",
  description: "",
  version: 1,
  status: { id: "n", name: "New", category: "new" },
  type: { id: "t", name: "Request" },
  priority: "normal",
  impact: null,
  urgency: null,
  requester: { id: "1", name: "Mina" },
  assignee: null,
  team: null,
  customer_org: null,
  custom_fields: {},
  timers: [],
  created_at: new Date().toISOString(),
  updated_at: new Date().toISOString(),
  resolved_at: null,
};

const ticketAnswers = {
  "GET /api/v1/tickets/SUP-1": ticket,
  "GET /api/v1/projects/SUP/config": {
    workflow: { restrict_transitions: false, statuses: [] },
    types: [],
    fields: [],
    staff: [],
  },
  "GET /api/v1/tickets/SUP-1/links": [ticketLink],
};

test("staff see where a ticket also is, and decide about a conflict", async () => {
  const { sent, answers: all } = fakeServer("agent", {
    ...ticketAnswers,
    "POST /api/v1/tickets/SUP-1/conflicts/k1": () => Response.json({}, { status: 409 }),
  });
  open("/agent/tickets/SUP-1");
  const panel = within(await screen.findByRole("region", { name: "Other systems" }));
  expect(panel.getByRole("link", { name: /ABC-12/ })).toHaveAttribute(
    "href",
    "https://acme.example/ABC-12",
  );
  expect(panel.getByText(/in Acme Desk \(Acme\)/)).toBeVisible();
  expect(panel.getByText("Status: the workflow does not allow this")).toBeVisible();

  const conflict = within(panel.getByRole("region", { name: "Title was changed on both sides" }));
  expect(conflict.getByText("Ours")).toBeVisible();
  expect(conflict.getByText("Empty")).toBeVisible();
  const keep = { name: "Title: keep the value from “Acme”" };
  await userEvent.click(conflict.getByRole("button", keep));
  expect(await conflict.findByRole("alert")).toHaveTextContent(
    "One of the values has just changed",
  );
  expect(sent[0]).toEqual({
    call: "POST /api/v1/tickets/SUP-1/conflicts/k1",
    body: { side: "remote", revision: 3 },
  });

  const decided = { ...ticketLink.conflicts[0], choice: "remote" };
  all["POST /api/v1/tickets/SUP-1/conflicts/k1"] = null;
  all["GET /api/v1/tickets/SUP-1/links"] = [{ ...ticketLink, conflicts: [decided] }];
  await userEvent.click(conflict.getByRole("button", keep));
  expect(await conflict.findByText(/Decided for “Acme”/)).toBeVisible();
  expect(conflict.queryByRole("button")).toBeNull();
});

test("a ticket that is nowhere else has no such panel", async () => {
  fakeServer("agent", { ...ticketAnswers, "GET /api/v1/tickets/SUP-1/links": [] });
  open("/agent/tickets/SUP-1");
  await screen.findByRole("heading", { level: 1, name: "Broken" });
  expect(screen.queryByRole("region", { name: "Other systems" })).toBeNull();
});

test("only administrators can open connections", async () => {
  fakeServer("manager", { ...answers, "GET /api/v1/tickets": { items: [], next_cursor: null } });
  open("/admin/connections/c1");
  expect(await screen.findByRole("heading", { level: 1, name: "Tickets" })).toBeVisible();
});
