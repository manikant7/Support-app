import { createMemoryHistory } from "@tanstack/react-router";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test } from "vitest";
import { makeApp } from "../../app";
import { fakeServer } from "../../fake-server";
import type { Schemas } from "../../api";

const STATUS = "00000000-0000-0000-0000-000000000001";
const FIELD = "00000000-0000-0000-0000-000000000002";
const DELETED = "00000000-0000-0000-0000-000000000009";
const RULES = "/api/v1/projects/SUP/automation-rules";

const rule: Schemas["RuleOut"] = {
  id: "r",
  name: "Close old ones",
  is_enabled: true,
  triggers: [{ kind: "in_category", field: null, category: "resolved", hours: 24 }],
  match_any: false,
  conditions: [],
  actions: [{ kind: "status", target: STATUS, value: null, subject: null, text: null }],
  problems: [],
  is_failing: false,
};

let server: ReturnType<typeof fakeServer>;

beforeEach(() => {
  server = fakeServer("manager", {
    "GET /api/v1/projects/SUP/config": {
      workflow: {
        restrict_transitions: false,
        statuses: [{ id: STATUS, name: "Done", category: "closed", next: [] }],
      },
      types: [],
      fields: [
        {
          id: FIELD,
          name: "People affected",
          hint: "",
          type: "number",
          options: [],
          required: false,
          customer_visible: false,
        },
      ],
      staff: [],
    },
  });
});

const open = () =>
  render(makeApp(createMemoryHistory({ initialEntries: ["/admin/projects/SUP?tab=automation"] })));

const press = async (name: string) => userEvent.click(await screen.findByRole("button", { name }));

const group = (name: string) => within(screen.getByRole("group", { name }));

test("a rule is put together from rows and sent as a whole", { timeout: 20_000 }, async () => {
  open();
  await press("Add a rule");
  expect(screen.getByRole("heading", { level: 2, name: "Add a rule" })).toHaveFocus();
  await userEvent.type(screen.getByLabelText("Name"), "Big trouble");

  const when = group("When");
  await userEvent.selectOptions(when.getByLabelText("This happens"), "A ticket is changed");
  await userEvent.selectOptions(when.getByLabelText("Field"), "People affected");

  await press("Add a condition");
  await press("Add a condition");
  const [first, second] = group("If")
    .getAllByRole("listitem")
    .filter((item) => within(item).queryByLabelText("Field")) as [HTMLElement, HTMLElement];
  await userEvent.selectOptions(within(first).getByLabelText("Field"), "Title");
  await userEvent.type(within(first).getByLabelText("Value"), "outage");
  await userEvent.type(within(first).getByLabelText("Another value"), "does not work");
  await userEvent.selectOptions(within(second).getByLabelText("Field"), "People affected");
  await userEvent.selectOptions(within(second).getByLabelText("Comparison"), "is not");
  await userEvent.type(within(second).getByLabelText("Value"), "10");
  await userEvent.selectOptions(screen.getByLabelText("Conditions that must be met"), "any");

  await press("Add an action");
  await userEvent.selectOptions(screen.getAllByLabelText("Do this")[0]!, "Add an internal note");
  await userEvent.type(screen.getByLabelText("Text"), "Look at {{{{ticket.kye}}");
  await userEvent.selectOptions(group("Then").getByLabelText("Value"), "Done");
  await press("Move action 2 up");

  await press("Save");
  expect(await screen.findByRole("alert")).toHaveTextContent("{{ticket.kye}}");
  expect(server.sent).toEqual([]);
  await userEvent.clear(screen.getByLabelText("Text"));
  await userEvent.type(screen.getByLabelText("Text"), "Look at {{{{ticket.key}}");
  await press("Save");

  expect(await screen.findByText("Saved.")).toBeVisible();
  expect(server.sent).toEqual([
    {
      call: `POST ${RULES}`,
      body: {
        name: "Big trouble",
        is_enabled: true,
        triggers: [{ kind: "changed", field: `custom:${FIELD}`, category: null, hours: null }],
        match_any: true,
        conditions: [
          { field: "title", operator: "contains", values: ["outage", "does not work"] },
          { field: `custom:${FIELD}`, operator: "is_not", values: [10] },
        ],
        actions: [
          { kind: "status", target: STATUS, value: null, subject: null, text: null },
          {
            kind: "note",
            target: null,
            value: null,
            subject: null,
            text: "Look at {{ticket.key}}",
          },
        ],
      },
    },
  ]);
});

test("a rule stays the same when it is only opened and saved", async () => {
  const content = {
    name: "Everything",
    is_enabled: false,
    triggers: rule.triggers,
    match_any: true,
    conditions: [
      { field: "priority", operator: "is", values: ["high", "urgent"] },
      { field: "assignee", operator: "empty", values: [] },
      { field: `custom:${FIELD}`, operator: "is", values: [0, 2.5] },
    ],
    actions: [
      ...rule.actions,
      { kind: "priority", target: null, value: "low", subject: null, text: null },
      { kind: "assignee", target: null, value: null, subject: null, text: null },
      { kind: "field", target: FIELD, value: 0, subject: null, text: null },
      { kind: "email_assignee", target: null, value: null, subject: "S", text: "T" },
    ],
  };
  server.answers[`GET ${RULES}`] = [{ ...rule, ...content }];
  open();
  await press("Edit Everything");
  await press("Save");
  expect(await screen.findByText("Saved.")).toBeVisible();
  expect(server.sent).toEqual([{ call: "PUT /api/v1/automation-rules/r", body: content }]);
});

test("a rule can only wait for one time", async () => {
  server.answers[`GET ${RULES}`] = [rule];
  open();
  await press("Edit Close old ones");
  await press("Add an event");
  await userEvent.selectOptions(screen.getAllByLabelText("This happens")[1]!, "no_update");
  await press("Save");
  expect(await screen.findByRole("alert")).toHaveTextContent("A rule can only wait for one time.");
  expect(server.sent).toEqual([]);
});

test("what no longer exists is marked, and must be corrected", async () => {
  server.answers[`GET ${RULES}`] = [
    {
      ...rule,
      actions: [{ ...rule.actions[0], target: DELETED }],
      problems: [{ part: "actions", index: 0 }],
    },
  ];
  open();
  expect(await screen.findByText(/^This rule is skipped/)).toBeVisible();
  await press("Edit Close old ones");
  const then = group("Then");
  expect(then.getByLabelText("Value")).toHaveDisplayValue("no longer available");
  expect(then.getByText(/^This refers to something that no longer exists/)).toBeVisible();
  await press("Save");
  expect(await screen.findByText(/Correct it first/)).toBeVisible();
  expect(server.sent).toEqual([]);

  await userEvent.selectOptions(then.getByLabelText("Value"), "Done");
  expect(then.queryByText(/no longer exists/)).toBeNull();
  await press("Save");
  expect(await screen.findByText("Saved.")).toBeVisible();
});

test("trying a rule shows what it would do, without saving it", async () => {
  server.answers[`GET ${RULES}`] = [
    { ...rule, conditions: [{ field: "priority", operator: "is", values: ["low"] }] },
  ];
  server.answers[`POST ${RULES}/try`] = {
    matches: true,
    conditions: [true],
    actions: [{ error: "this change of status is not allowed", subject: null, text: null }],
  };
  open();
  await press("Edit Close old ones");
  await userEvent.type(screen.getByLabelText("Key of a ticket"), "sup-1{Enter}");

  expect(await screen.findByText(/The rule applies to SUP-1/)).toBeVisible();
  expect(screen.getByText(/Priority is Low/)).toHaveTextContent("yes");
  expect(screen.getByText(/Set the status: Done/)).toHaveTextContent(
    "This would fail: this change of status is not allowed",
  );
  expect(server.sent.map(({ call }) => call)).toEqual([`POST ${RULES}/try`]);
  expect(server.sent[0]?.body).toMatchObject({ ticket: "SUP-1", rule: { name: rule.name } });
});

test("rules can be ordered and switched off, and show that they fail", async () => {
  const other = { ...rule, id: "s", name: "Second", is_failing: true };
  server.answers[`GET ${RULES}`] = [rule, other];
  server.answers[`PUT ${RULES}/order`] = [other, rule];
  server.answers["GET /api/v1/automation-rules/s/runs"] = [
    {
      id: "1",
      ticket: "SUP-7",
      event: "in_category",
      outcome: "failed",
      errors: [{ action: 0, error: "no such status" }],
      created_at: "2026-06-15T12:00:00Z",
    },
  ];
  open();
  const rows = await screen.findAllByRole("listitem");
  expect(rows[0]).toHaveTextContent("“Resolved” for 24 hours");
  expect(rows[1]).toHaveTextContent("Something went wrong the last few times");

  await press("Move Second up");
  expect(server.sent[0]).toEqual({ call: `PUT ${RULES}/order`, body: { ids: ["s", "r"] } });
  await expect.poll(() => screen.getAllByRole("listitem")[0]?.textContent).toContain("Second");
  await press("Turn off Second");
  expect(server.sent[1]).toEqual({
    call: "PUT /api/v1/automation-rules/s/enabled",
    body: { is_enabled: false },
  });

  await press("Log of Second");
  const log = within(screen.getByRole("dialog"));
  expect(await log.findByText("action 1: no such status")).toBeVisible();
  expect(log.getByRole("link", { name: "SUP-7" })).toHaveAttribute("href", "/agent/tickets/SUP-7");
});
