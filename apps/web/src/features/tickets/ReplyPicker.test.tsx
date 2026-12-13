import { QueryClientProvider } from "@tanstack/react-query";
import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from "@tanstack/react-router";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test } from "vitest";
import { makeQueryClient } from "../../api";
import { Markdown } from "../../components/Markdown";
import { fakeServer } from "../../fake-server";
import { Composer } from "./Composer";

let server: ReturnType<typeof fakeServer>;

beforeEach(() => {
  Element.prototype.scrollIntoView = () => {};
  server = fakeServer("agent", {
    "GET /api/v1/tickets/SUP-1/canned-replies": [
      { id: "a", title: "Ask for details", text: "When did it start, Lena?", is_personal: false },
      { id: "b", title: "Greeting", text: "Hello Lena", is_personal: true },
      { id: "c", title: "Solved", text: "It works again.", is_personal: false },
    ],
  });
});

async function open() {
  const route = createRootRoute({ component: () => <Composer ticketKey="SUP-1" isStaff /> });
  const router = createRouter({ routeTree: route, history: createMemoryHistory() });
  render(
    <QueryClientProvider client={makeQueryClient(() => {})}>
      {/* Only the types know the routes of the real application. */}
      <RouterProvider router={router as never} />
    </QueryClientProvider>,
  );
  return screen.findByLabelText<HTMLTextAreaElement>("Reply to the customer");
}

const openPicker = async () => {
  await userEvent.click(screen.getByRole("button", { name: "Insert a canned reply" }));
  return screen.findByRole("combobox", { name: "Search replies" });
};

test("a reply is found and inserted at the caret with the keyboard alone", async () => {
  const textarea = await open();
  await userEvent.type(textarea, "Hi! Bye!");
  textarea.setSelectionRange(4, 4);
  const search = await openPicker();

  const active = () => document.getElementById(search.getAttribute("aria-activedescendant") ?? "");
  expect(active()).toHaveTextContent("Ask for details");
  await userEvent.type(search, "{ArrowUp}");
  expect(active()).toHaveTextContent("Solved");
  expect(active()).toHaveAttribute("aria-selected", "true");
  await userEvent.type(search, "LENA hello");
  expect(screen.getAllByRole("option")).toHaveLength(1);
  expect(active()).toHaveTextContent("Greeting");
  await userEvent.type(search, "{Enter}");

  expect(screen.queryByRole("dialog")).toBeNull();
  await waitFor(() => expect(textarea).toHaveValue("Hi! Hello LenaBye!"));
  expect(textarea).toHaveFocus();
  expect(textarea.selectionStart).toBe(14);
  expect(server.sent).toEqual([]);

  // The form knows the new text too, and not only the page.
  await userEvent.type(textarea, "{Control>}{Enter}{/Control}", { skipClick: true });
  expect(server.sent[0]?.body).toEqual({ body: "Hi! Hello LenaBye!", visibility: "public" });
});

test("keys in the picker never send what has been written so far", async () => {
  const textarea = await open();
  await userEvent.type(textarea, "Not finished");
  const search = await openPicker();

  await userEvent.type(search, "no such reply{Enter}{Control>}{Enter}{/Control}");
  expect(screen.getByText("No replies match.")).toBeVisible();
  const dialog = within(screen.getByRole("dialog"));
  dialog.getByRole("button", { name: "Cancel" }).focus();
  await userEvent.keyboard("{Control>}{Enter}{/Control}");

  expect(textarea).toHaveValue("Not finished");
  expect(server.sent).toEqual([]);
});

test("a reply can be chosen with the mouse, and replaces the selection", async () => {
  const textarea = await open();
  await userEvent.type(textarea, "Dear X");
  textarea.setSelectionRange(0, 6);
  await openPicker();
  await userEvent.click(await screen.findByText("Solved"));
  await waitFor(() => expect(textarea).toHaveValue("It works again."));
});

test("values that the server has escaped show no links or formatting", () => {
  // As `escape_markdown` makes them. test_replies.py checks that.
  const { container } = render(
    <Markdown>
      {"\\[a\\](https:/\u2060/evil.example) https:/\u2060/evil.example www\u2060.evil.example " +
        "a@\u2060evil.example \\*\\*b\\*\\* \\<b\\>"}
    </Markdown>,
  );
  expect(container.querySelector("a, strong, b")).toBeNull();
  expect(container.textContent).toContain("[a](https:/\u2060/evil.example)");
});
