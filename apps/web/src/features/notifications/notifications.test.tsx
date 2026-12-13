import { createMemoryHistory } from "@tanstack/react-router";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import type { Role, Schemas } from "../../api";
import { makeApp } from "../../app";

/** Answers for "METHOD /path". Everything else is an empty list. */
let answers: Record<string, (request: Request) => Response | Promise<Response>>;
let requests: string[];
let sources: { onmessage?: (message: { data: string }) => void }[];
let unread: number;

const notification = (n: number, more: object = {}): Schemas["NotificationOut"] => ({
  id: `n${n}`,
  kind: "mentioned",
  actor: "Jonas Weber",
  ticket_key: "SUP-1",
  ticket_title: `Title ${n}`,
  comment_id: `c${n}`,
  created_at: "2026-06-15T12:00:00Z",
  is_read: false,
  ...more,
});

const signInAs = (role: Role) => {
  answers["GET /api/v1/auth/me"] = () =>
    Response.json({
      id: "00000000-0000-0000-0000-000000000001",
      email: "mina@example.com",
      name: "Mina",
      role,
      is_active: true,
      all_projects: true,
      customer_org: null,
    });
};

beforeEach(() => {
  requests = [];
  sources = [];
  unread = 0;
  answers = {
    "GET /api/v1/tickets": () => Response.json({ items: [], next_cursor: null }),
    "GET /api/v1/notifications/unread": () => Response.json({ unread }),
    "GET /api/v1/notifications": () => Response.json({ items: [], next_cursor: null }),
  };
  vi.stubGlobal("fetch", (request: Request) => {
    const name = `${request.method} ${new URL(request.url).pathname}`;
    requests.push(name);
    return Promise.resolve(answers[name]?.(request) ?? Response.json([]));
  });
  vi.stubGlobal(
    "EventSource",
    class {
      onmessage?: (message: { data: string }) => void;
      constructor() {
        sources.push(this);
      }
      close() {}
    },
  );
});

const open = (path: string) => render(makeApp(createMemoryHistory({ initialEntries: [path] })));

test("the bell says how many are unread, and follows live events on every page", async () => {
  signInAs("agent");
  open("/notifications");
  expect(await screen.findByRole("link", { name: "Notifications" })).toBeVisible();
  expect(sources).toHaveLength(1);

  for (const [count, label] of [
    [2, "Notifications, 2 unread"],
    [100, "Notifications, more than 99 unread"],
    [0, "Notifications"],
  ] as const) {
    unread = count;
    act(() => sources[0]!.onmessage?.({ data: '{"kind": "notification"}' }));
    expect(await screen.findByRole("link", { name: label })).toBeVisible();
  }
});

test("customers have no live events", async () => {
  signInAs("customer");
  unread = 1;
  open("/portal");
  expect(await screen.findByRole("link", { name: "Notifications, 1 unread" })).toBeVisible();
  expect(sources).toHaveLength(0);
});

test("notifications are listed in pages and marked as read", async () => {
  signInAs("agent");
  const first = notification(1);
  const second = notification(2, { kind: "sla_breached", actor: null, comment_id: null });
  answers["GET /api/v1/notifications"] = (request) =>
    Response.json(
      new URL(request.url).searchParams.has("cursor")
        ? { items: [notification(3, { is_read: true })], next_cursor: null }
        : { items: [first, second], next_cursor: "n2" },
    );
  const nothing = () => new Response(null, { status: 204 });
  let upTo: unknown;
  answers["POST /api/v1/notifications/n1/read"] = nothing;
  answers["POST /api/v1/notifications/read"] = async (request) => {
    upTo = await request.json();
    return nothing();
  };
  open("/notifications");
  const mention = await screen.findByRole("link", { name: "Jonas Weber mentioned you: Title 1" });
  expect(mention).toHaveAttribute("href", "/agent/tickets/SUP-1#comment-c1");
  expect(screen.getByRole("link", { name: "A ticket is overdue: Title 2" })).toHaveAttribute(
    "href",
    "/agent/tickets/SUP-1",
  );
  await userEvent.click(screen.getByRole("button", { name: "Show more" }));
  await screen.findByRole("link", { name: /Title 3/ });
  expect(screen.getAllByText(/^Unread/)).toHaveLength(2);

  first.is_read = true;
  await userEvent.click(
    screen.getByRole("button", { name: "Mark as read: Jonas Weber mentioned you, SUP-1" }),
  );
  await waitFor(() => expect(screen.getAllByText(/^Unread/)).toHaveLength(1));
  await userEvent.click(screen.getByRole("button", { name: "Mark all as read" }));
  await waitFor(() => expect(upTo).toEqual({ up_to: "n1" }));
});

test("a notification leads a customer to the comment, and is read then", async () => {
  signInAs("customer");
  answers["GET /api/v1/notifications"] = () =>
    Response.json({ items: [notification(1)], next_cursor: null });
  answers["GET /api/v1/tickets/SUP-1"] = () =>
    Response.json({
      key: "SUP-1",
      title: "Title 1",
      description: "",
      status: { id: "s", name: "Open", category: "open" },
      requester: { id: "1", name: "Mina" },
      custom_fields: {},
      created_at: "2026-06-15T12:00:00Z",
    });
  const me = "00000000-0000-0000-0000-000000000001";
  const comment = (n: number, body: string) => ({
    id: `c${n}`,
    author: { id: "2", name: "Jonas Weber" },
    author_name: null,
    visibility: "public",
    body,
    created_at: `2026-06-15T12:00:0${n}Z`,
  });
  answers["GET /api/v1/tickets/SUP-1/comments"] = () =>
    Response.json([comment(0, "Hello"), comment(1, `Hi [@Mina](mention:${me})`)]);
  open("/notifications");
  await userEvent.click(await screen.findByRole("link", { name: /mentioned you/ }));
  const mention = await screen.findByText("@Mina");
  expect(mention).toHaveClass("mention-self");
  await waitFor(() => expect(mention.closest("li")).toHaveFocus());
  expect(requests).toContain("POST /api/v1/notifications/n1/read");
});

test("settings are shown for the kinds one can get, and saved together", async () => {
  signInAs("agent");
  answers["GET /api/v1/notification-settings"] = () =>
    Response.json([
      { kind: "mentioned", in_app: true, email: true },
      { kind: "commented", in_app: true, email: false },
    ]);
  let saved: unknown;
  answers["PUT /api/v1/notification-settings"] = async (request) => {
    saved = await request.json();
    return Response.json(saved);
  };
  open("/account");
  const section = within(await screen.findByRole("region", { name: "Tell me about" }));
  expect(await section.findByRole("checkbox", { name: "Mentions of me: By email" })).toBeChecked();
  await userEvent.click(section.getByRole("checkbox", { name: "Mentions of me: By email" }));
  await userEvent.click(section.getByRole("checkbox", { name: /^Comments on .* By email$/ }));
  await userEvent.click(section.getByRole("button", { name: "Save" }));
  expect(await section.findByText("Saved.")).toBeVisible();
  expect(saved).toEqual([
    { kind: "mentioned", in_app: true, email: false },
    { kind: "commented", in_app: true, email: true },
  ]);
});
