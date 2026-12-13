import { createMemoryHistory } from "@tanstack/react-router";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { makeApp } from "../../app";
import { fakeServer } from "../../fake-server";
import { guides, resolveLink } from "./guides";
import { readHeadings } from "./headings";

const open = (path: string) => render(makeApp(createMemoryHistory({ initialEntries: [path] })));

beforeEach(() => {
  fakeServer("customer", { "GET /api/v1/notifications/unread": { unread: 0 } });
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  Element.prototype.scrollIntoView = () => {};
});

test("headings have the same IDs as on GitHub, and code has none", () => {
  const text = "# A\n\n## 5. Optional: `x` at once\n\n```\n# not this\n```\n\n### Text\n### Text\n";
  expect(readHeadings(text)).toEqual([
    { id: "a", text: "A", level: 1, line: 1 },
    { id: "5-optional-x-at-once", text: "5. Optional: x at once", level: 2, line: 3 },
    { id: "text", text: "Text", level: 3, line: 9 },
    { id: "text-1", text: "Text", level: 3, line: 10 },
  ]);
});

test.each(guides.map((guide) => [guide.id, guide] as const))(
  "every link in %s leads somewhere",
  (_, guide) => {
    for (const [, href = ""] of guide.text.matchAll(/\]\(([^)\s]+)\)/g)) {
      const target = resolveLink(guide.id, href);
      if (!target || "url" in target || !target.hash) continue;
      const { headings } = guides.find((item) => item.id === target.guide)!;
      expect(headings.map(({ id }) => id)).toContain(target.hash);
    }
  },
);

test("the question mark leads to an index of all guides, in another tab", async () => {
  open("/help");
  expect(await screen.findByRole("heading", { level: 1, name: "Help" })).toBeVisible();
  const icon = screen.getByRole("link", { name: "Help (opens in a new tab)" });
  expect(icon).toHaveAttribute("href", "/help");
  expect(icon).toHaveAttribute("target", "support-app-help");
  for (const { title } of guides) {
    expect(screen.getByRole("link", { name: title })).toBeVisible();
  }
  await userEvent.click(screen.getByRole("link", { name: "Mention someone" }));
  expect(await screen.findByRole("heading", { level: 1, name: "User guide" })).toBeVisible();
  await waitFor(() =>
    expect(screen.getByRole("heading", { name: "Mention someone" })).toHaveFocus(),
  );
});

test("all headings of a guide are in its index, and lead to the right one of the same name", async () => {
  open("/help/user-guide");
  const index = within(await screen.findByRole("navigation", { name: "Contents" }));
  const [first, second] = index.getAllByRole("link", { name: "Service levels" });
  expect(first).toHaveAttribute("href", "/help/user-guide#service-levels");
  await userEvent.click(second!);
  await waitFor(() => expect(document.activeElement?.id).toBe("service-levels-1"));
  expect(second).toHaveAttribute("aria-current", "page");
  expect(first).not.toHaveAttribute("aria-current");
  for (const { id } of guides[0]!.headings) expect(document.getElementById(id)).not.toBeNull();
});

test("guides link to each other, but not to files for developers", async () => {
  open("/help/user-guide");
  const article = within(await screen.findByRole("article"));
  expect(article.queryByRole("link", { name: "developer guide" })).toBeNull();
  expect(article.getByText(/The format is described in the developer guide/)).toBeVisible();
  await userEvent.click(article.getByRole("link", { name: "Connect Jira Cloud" }));
  expect(
    await screen.findByRole("heading", { level: 1, name: "Connect Jira Cloud" }),
  ).toBeVisible();
});

test("a guide that does not exist is not found", async () => {
  open("/help/developer-guide");
  expect(await screen.findByRole("heading", { name: "Page not found" })).toBeVisible();
});
