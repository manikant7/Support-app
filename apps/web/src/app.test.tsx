import { createMemoryHistory } from "@tanstack/react-router";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import type { Role, User } from "./api";
import { makeApp } from "./app";

/** Answers for "METHOD /path". Everything else is an empty list. */
let answers: Record<string, (request: Request) => Response>;

const user = (role: Role): User => ({
  id: "1",
  email: "mina@example.com",
  name: "Mina",
  role,
  is_active: true,
  all_projects: true,
  customer_org: null,
});

beforeEach(() => {
  answers = {
    "GET /api/v1/auth/me": () => Response.json({ detail: "" }, { status: 401 }),
    "GET /api/v1/auth/options": () => Response.json({ oidc_name: null }),
    "GET /api/v1/tickets": () => Response.json({ items: [], next_cursor: null }),
  };
  vi.stubGlobal("fetch", (request: Request) => {
    const answer = answers[`${request.method} ${new URL(request.url).pathname}`];
    return Promise.resolve(answer ? answer(request) : Response.json([]));
  });
  vi.stubGlobal(
    "EventSource",
    class {
      close() {}
    },
  );
});

const signInAs = (role: Role) => {
  answers["GET /api/v1/auth/me"] = () => Response.json(user(role));
};

const open = (path: string) => render(makeApp(createMemoryHistory({ initialEntries: [path] })));

const heading = (name: string) => screen.findByRole("heading", { level: 1, name });

test("signing in leads to the page that was asked for", async () => {
  answers["POST /api/v1/auth/login"] = () => Response.json(user("agent"));
  open("/agent/new");
  await heading("Sign in");

  await userEvent.type(screen.getByLabelText("Email"), "mina@example.com");
  await userEvent.type(screen.getByLabelText("Password"), "secret");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

  expect(await heading("New ticket")).toBeVisible();
});

test("a wrong password is explained", async () => {
  answers["POST /api/v1/auth/login"] = () => Response.json({}, { status: 401 });
  open("/login");
  await userEvent.type(await screen.findByLabelText("Email"), "mina@example.com");
  await userEvent.type(screen.getByLabelText("Password"), "secret");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("The email or password is wrong.");
});

test.each([
  ["customer", "/", "How can we help?"],
  ["customer", "/agent", "How can we help?"],
  ["customer", "/articles/new", "How can we help?"],
  ["agent", "/portal/requests", "Tickets"],
  ["agent", "/", "Tickets"],
  ["agent", "/admin", "Tickets"],
  ["manager", "/admin", "Projects"],
  ["manager", "/admin/people", "Tickets"],
  ["admin", "/admin/people", "People"],
] as const)("a %s who opens %s sees %s", async (role, path, title) => {
  signInAs(role);
  open(path);
  expect(await heading(title)).toBeVisible();
});

test("a session that ended leads back to signing in", async () => {
  signInAs("agent");
  answers["GET /api/v1/tickets"] = () => Response.json({}, { status: 401 });
  open("/agent");
  expect(await heading("Sign in")).toBeVisible();
});

test("a server error is shown and can be retried", async () => {
  signInAs("admin");
  answers["GET /api/v1/teams"] = () => Response.json({}, { status: 400 });
  open("/admin/teams");
  expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong.");

  answers["GET /api/v1/teams"] = () => Response.json([{ id: "1", name: "Core", members: [] }]);
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByText("Core")).toBeVisible();
});

test("unsaved settings survive refetching, and are then sent as a whole", async () => {
  signInAs("manager");
  const statuses = [
    { id: "n", name: "New", category: "new", next: ["o"] },
    { id: "o", name: "Open", category: "open", next: ["d"] },
    { id: "d", name: "Done", category: "resolved", next: [] },
  ];
  answers["GET /api/v1/projects/SUP/config"] = () =>
    Response.json({
      workflow: { restrict_transitions: true, statuses },
      types: [],
      fields: [],
      staff: [],
    });
  let sent: unknown;
  answers["PUT /api/v1/projects/SUP/workflow"] = (request) => {
    sent = request.json();
    return Response.json({});
  };
  open("/admin/projects/SUP");

  await userEvent.click(await screen.findByRole("button", { name: "Move Done up" }));
  await userEvent.click(screen.getByRole("button", { name: "Add a status" }));
  const names = screen.getAllByLabelText("Name");
  await userEvent.type(names.at(-1)!, "open");
  await userEvent.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Every name can only be used once.");

  await userEvent.clear(names.at(-1)!);
  await userEvent.type(names.at(-1)!, "Triage");
  window.dispatchEvent(new Event("visibilitychange")); // refetches
  expect(screen.getAllByLabelText("Name").at(-1)).toHaveValue("Triage");
  await userEvent.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText("Saved.")).toBeVisible();
  expect(await sent).toEqual({
    restrict_transitions: true,
    statuses: [
      { id: "n", name: "New", category: "new", next: [2] },
      { id: "d", name: "Done", category: "resolved", next: [] },
      { id: "o", name: "Open", category: "open", next: [1] },
      { id: null, name: "Triage", category: "open", next: [] },
    ],
  });
});

test("a person cannot be saved while their project access is unknown", async () => {
  signInAs("admin");
  answers["GET /api/v1/users"] = () => Response.json([{ ...user("agent"), id: "2", name: "Ines" }]);
  answers["GET /api/v1/users/2/project-access"] = () => Response.json({}, { status: 400 });
  open("/admin/people");
  await userEvent.click(await screen.findByRole("button", { name: "Edit Ines" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong.");
  expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
});

test("unknown addresses show a not found page", async () => {
  open("/nope");
  expect(await heading("Page not found")).toBeVisible();
});

test("the chosen theme is applied and remembered", async () => {
  signInAs("agent");
  open("/agent");
  await userEvent.selectOptions(await screen.findByLabelText("Theme"), "Dark");

  expect(document.documentElement.dataset.theme).toBe("dark");
  expect(localStorage.getItem("theme")).toBe("dark");
});
