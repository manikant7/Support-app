import { render, screen } from "@testing-library/react";
import i18next from "i18next";
import { expect, test } from "vitest";
import { describeChange, mergeTimeline } from "../features/tickets/Timeline";
import type { CustomField } from "../api";
import { CustomFieldInputs, formatCustomField, readCustomFields } from "./CustomFields";
import { formatMinutes, parseMinutes } from "./duration";
import { Markdown } from "./Markdown";
import { formatTime } from "./Time";

test("user text cannot inject HTML, scripts or tracking images", () => {
  const { container } = render(
    <Markdown>
      {
        '<script>alert(1)</script>\n\n[link](javascript:alert(1)) ![pixel](https://evil.example/p.png)\n\n<img src="x">'
      }
    </Markdown>,
  );
  expect(container.querySelector("script, img")).toBeNull();
  expect(screen.getByText("link").getAttribute("href")).not.toContain("javascript");
  expect(screen.getByText("pixel")).toHaveAttribute("href", "https://evil.example/p.png");
});

test("mentions are shown as names, and those of the reader stand out", () => {
  const id = (n: number) => `00000000-0000-0000-0000-00000000000${n}`;
  const { container } = render(
    <Markdown readerId={id(1)}>
      {`[@Mina \\[x\\] \\*y\\* &#91;z&#93;](mention:${id(1)}) [@Jonas](mention:${id(2)})

[@bad](mention:1) [@worse](mentions:${id(1)}) ![@image](mention:${id(1)})`}
    </Markdown>,
  );
  expect(screen.getByText("@Mina [x] *y* [z]")).toHaveClass("mention", "mention-self");
  expect(screen.getByText("@Jonas")).toHaveClass("mention");
  expect(screen.getByText("@Jonas")).not.toHaveClass("mention-self");
  expect(container.querySelectorAll(".mention")).toHaveLength(2);
  expect(container.innerHTML).not.toContain("mention:");
});

test("times are relative for a week", () => {
  const now = Date.parse("2026-06-15T12:00:00Z");
  expect(formatTime("2026-06-15T11:59:40Z", "en", now)).toBe("now");
  expect(formatTime("2026-06-15T11:55:00Z", "en", now)).toBe("5 minutes ago");
  expect(formatTime("2026-06-14T11:00:00Z", "en", now)).toBe("yesterday");
  expect(formatTime("2026-06-01T12:00:00Z", "en", now)).toBe("Jun 1, 2026");
});

test("the timeline is in order of time, whatever the kind and precision", () => {
  const author = { id: "1", name: "Mina" };
  const comment = {
    id: "c",
    author,
    author_name: null,
    visibility: "public" as const,
    body: "",
    created_at: "",
  };
  const items = mergeTimeline(
    [{ ...comment, created_at: "2026-06-15T12:00:00.500000Z" }],
    [],
    [
      { id: "h1", actor: author, changes: [], created_at: "2026-06-15T12:00:00Z" },
      { id: "h2", actor: author, changes: [], created_at: "2026-06-15T12:00:01Z" },
    ],
  );
  expect(items.map((item) => item.entry.id)).toEqual(["h1", "c", "h2"]);
});

test("changes are described in words", () => {
  const describe = (field: string, old: string | null, next: string | null) =>
    describeChange(i18next.t, { field, old, new: next });
  expect(describe("status", "New", "With supplier")).toBe(
    "changed status from New to With supplier",
  );
  expect(describe("impact", null, "high")).toBe("changed impact from nothing to High");
  expect(describe("custom:Root cause", null, "DNS")).toBe("changed Root cause from nothing to DNS");
  expect(describe("assignee", null, "Mina")).toBe("changed assignee from nothing to Mina");
  expect(describe("description", "a", "b")).toBe("edited the description");
});

test.each([
  ["30m", 30],
  ["30", 30],
  [" 4h ", 240],
  ["1h 30m", 90],
  ["1h30", 90],
  ["2.5H", 150],
  ["1,5h", 90],
  ["0", null],
  ["", null],
  ["2d", null],
  ["-5m", null],
])("the duration %j is %j minutes", (value, minutes) => {
  expect(parseMinutes(value)).toBe(minutes);
});

test("durations can be read back", () => {
  for (const minutes of [1, 59, 60, 61, 600]) {
    expect(parseMinutes(formatMinutes(i18next.t, minutes))).toBe(minutes);
  }
});

test("custom fields keep their values", () => {
  const field = (id: string, type: CustomField["type"]): CustomField => ({
    id,
    name: id,
    type,
    hint: "",
    options: type === "select" ? ["A"] : [],
    required: false,
    customer_visible: false,
  });
  const fields = [
    field("text", "text"),
    field("number", "number"),
    field("date", "date"),
    field("select", "select"),
    field("checkbox", "checkbox"),
    field("empty", "number"),
  ];
  const values = {
    text: "x",
    number: 0,
    date: "2026-03-01",
    // No longer one of the options.
    select: "B",
    checkbox: true,
    empty: null,
  };
  const { container } = render(
    <form>
      <CustomFieldInputs fields={fields} values={values} />
    </form>,
  );
  const form = new FormData(container.querySelector("form")!);
  expect(readCustomFields(form, fields)).toEqual(values);
  const shown = fields.map((f) =>
    formatCustomField(i18next.t, "en", f, values[f.id as keyof typeof values]),
  );
  expect(shown).toEqual(["x", "0", "Mar 1, 2026", "B", "Yes", null]);
});
