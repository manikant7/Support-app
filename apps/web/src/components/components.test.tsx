import { render, screen } from "@testing-library/react";
import i18next from "i18next";
import { expect, test } from "vitest";
import { describeChange, mergeTimeline } from "../features/tickets/Timeline";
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

test("times are relative for a week", () => {
  const now = Date.parse("2026-06-15T12:00:00Z");
  expect(formatTime("2026-06-15T11:59:40Z", "en", now)).toBe("now");
  expect(formatTime("2026-06-15T11:55:00Z", "en", now)).toBe("5 minutes ago");
  expect(formatTime("2026-06-14T11:00:00Z", "en", now)).toBe("yesterday");
  expect(formatTime("2026-06-01T12:00:00Z", "en", now)).toBe("Jun 1, 2026");
});

test("the timeline is in order of time, whatever the kind and precision", () => {
  const author = { id: "1", name: "Mina" };
  const comment = { id: "c", author, visibility: "public" as const, body: "", created_at: "" };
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
  expect(describe("status", "new", "waiting")).toBe("changed status from New to Waiting");
  expect(describe("assignee", null, "Mina")).toBe("changed assignee from nothing to Mina");
  expect(describe("description", "a", "b")).toBe("edited the description");
});
