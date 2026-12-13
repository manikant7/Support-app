import { QueryClientProvider } from "@tanstack/react-query";
import { act, createEvent, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { makeQueryClient, type Schemas } from "../../api";
import { Composer } from "./Composer";

type Person = Schemas["Mentionable"];

const id = (n: number) => `00000000-0000-0000-0000-00000000000${n}`;
const mina: Person = { id: id(1), name: "Mina Park", email: "mina@example.com" };
const minato: Person = { id: id(2), name: "Minato Abe", email: "abe@example.com" };
const mira: Person = { id: id(3), name: "Mira Long", email: "mira@example.com" };

let people: Person[];
let isComplete: boolean;
/** Requests for people that have not been answered, if `hold` is true. */
let hold: boolean;
let held: { q: string; signal: AbortSignal; answer: () => void }[];
let asked: string[];
let sent: unknown[];

beforeEach(() => {
  people = [mina, minato, mira];
  isComplete = true;
  hold = false;
  held = [];
  asked = [];
  sent = [];
  vi.stubGlobal("fetch", async (request: Request) => {
    const url = new URL(request.url);
    if (request.method === "POST") {
      sent.push(await request.json());
      return Response.json({}, { status: 201 });
    }
    const q = url.searchParams.get("q") ?? "";
    asked.push(`${url.searchParams.get("visibility")}:${q}`);
    const found = people.filter((person) => person.name.toLowerCase().includes(q.split(" ")[0]!));
    const answer = () => Response.json({ people: found, is_complete: isComplete && q !== "" });
    if (!hold) return answer();
    return new Promise<Response>((resolve, reject) => {
      held.push({ q, signal: request.signal, answer: () => resolve(answer()) });
      request.signal.addEventListener("abort", () =>
        reject(new DOMException("Aborted", "AbortError")),
      );
    });
  });
});

function open(isStaff = true) {
  render(
    <QueryClientProvider client={makeQueryClient(() => {})}>
      <Composer ticketKey="SUP-1" isStaff={isStaff} />
    </QueryClientProvider>,
  );
  return screen.getByRole<HTMLTextAreaElement>("textbox");
}

const names = () => screen.queryAllByRole("option").map((option) => option.textContent);
const highlighted = () =>
  document.getElementById(screen.getByRole("textbox").getAttribute("aria-activedescendant") ?? "")
    ?.textContent;
const isClosed = () => waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());

test("a person is chosen with the keyboard, and sent as a link", async () => {
  const user = userEvent.setup();
  const field = open();
  await user.type(field, "Hi @mi");
  await screen.findByRole("listbox", { name: "People to mention" });
  expect(names()).toEqual([
    "Mina Parkmina@example.com",
    "Minato Abeabe@example.com",
    "Mira Longmira@example.com",
  ]);
  expect(screen.getByText(/3 people found/)).toHaveAttribute("aria-live", "polite");
  expect(field).toHaveAttribute("aria-controls", screen.getByRole("listbox").id);

  expect(highlighted()).toContain("Mina Park");
  await user.keyboard("{ArrowUp}");
  expect(highlighted()).toContain("Mira Long");
  await user.keyboard("{ArrowDown}{ArrowDown}");
  expect(highlighted()).toContain("Minato Abe");
  expect(screen.getByRole("option", { selected: true })).toHaveTextContent("Minato Abe");
  await user.keyboard("{Enter}");
  expect(field).toHaveValue("Hi @Minato Abe ");
  expect(field).toHaveFocus();
  expect(field).not.toHaveAttribute("aria-activedescendant");

  await user.keyboard("look");
  expect(field).toHaveValue("Hi @Minato Abe look");
  expect(screen.queryByRole("listbox")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Send reply" }));
  await waitFor(() =>
    expect(sent).toEqual([
      { body: `Hi [@Minato Abe](mention:${id(2)}) look`, visibility: "public" },
    ]),
  );
  expect(field).toHaveValue("");
});

test("a name can be put into the middle of a text", async () => {
  const user = userEvent.setup();
  const field = open();
  await user.type(field, "Ask  please");
  field.setSelectionRange(4, 4);
  await user.keyboard("@mira");
  await screen.findByRole("listbox");
  await user.keyboard("{Tab}");
  expect(field).toHaveValue("Ask @Mira Long please");
  expect(field.selectionStart).toBe("Ask @Mira Long".length);
  expect(field).toHaveFocus();
});

test("a person is chosen by pointing, and the field keeps the focus", async () => {
  const user = userEvent.setup();
  const field = open();
  await user.type(field, "@");
  await user.click(await screen.findByRole("option", { name: /Mira/ }));
  expect(field).toHaveValue("@Mira Long ");
  expect(field).toHaveFocus();
});

test("Escape closes the list for this @ only", async () => {
  const user = userEvent.setup();
  const field = open();
  await user.type(field, "@mi");
  await screen.findByRole("listbox");
  await user.keyboard("{Escape}");
  await isClosed();
  await user.keyboard("na{Enter}@");
  expect(field).toHaveValue("@mina\n@");
  expect(await screen.findByRole("listbox")).toBeVisible();
});

test("the list closes when the caret or the focus leaves", async () => {
  const user = userEvent.setup();
  const field = open();
  await user.type(field, "Hello @mi");
  await screen.findByRole("listbox");
  field.setSelectionRange(2, 2);
  fireEvent.select(field);
  await isClosed();
  await user.type(field, "n");
  await screen.findByRole("listbox");
  await user.click(screen.getByRole("button", { name: "Send reply" }));
  await isClosed();
});

test("Enter begins a new line if nobody matches", async () => {
  const user = userEvent.setup();
  const field = open();
  await user.type(field, "@xyz");
  await waitFor(() => expect(asked).toContain("public:xyz"));
  await user.keyboard("{Enter}b");
  expect(field).toHaveValue("@xyz\nb");
});

test("Ctrl+Enter sends, also while the list is open", async () => {
  const user = userEvent.setup();
  const field = open();
  await user.type(field, "Hi @mi");
  await screen.findByRole("listbox");
  await user.keyboard("{Control>}{Enter}{/Control}");
  await waitFor(() => expect(sent).toEqual([{ body: "Hi @mi", visibility: "public" }]));
  await isClosed();
  expect(field).toHaveValue("");
});

test("keys belong to the input method while it composes", async () => {
  const user = userEvent.setup();
  const field = open();
  await user.type(field, "@mi");
  await screen.findByRole("listbox");
  for (const how of [{ isComposing: true }, { keyCode: 229 }]) {
    for (const key of ["Enter", "Tab", "ArrowDown", "Escape"]) {
      const event = createEvent.keyDown(field, { key, ...how });
      fireEvent(field, event);
      expect(event.defaultPrevented).toBe(false);
    }
  }
  expect(highlighted()).toContain("Mina Park");
  expect(field).toHaveValue("@mi");
});

test("what is being composed is looked for", async () => {
  people = [{ id: id(4), name: "박민아", email: null }];
  const field = open();
  act(() => field.focus());
  fireEvent.compositionStart(field);
  fireEvent.change(field, { target: { value: "@박" } });
  expect(await screen.findByRole("option", { name: "박민아" })).toBeVisible();
});

test("nothing is suggested in addresses and code", async () => {
  const user = userEvent.setup();
  const field = open();
  await user.type(field, "mina@mi `@mi");
  await user.type(field, "{Enter}```{Enter}@mi");
  expect(field.value).toContain("```\n@mi");
  await new Promise((resolve) => setTimeout(resolve, 250));
  expect(asked).toEqual([]);
  expect(screen.queryByRole("listbox")).toBeNull();
});

test("typing asks once, and a complete answer is narrowed without asking again", async () => {
  const user = userEvent.setup();
  const field = open();
  await user.type(field, "@mi");
  await screen.findByRole("listbox");
  expect(asked).toEqual(["public:mi"]);
  await user.keyboard("na");
  await waitFor(() => expect(names()).toHaveLength(2));
  await user.keyboard("t");
  await waitFor(() => expect(names()).toEqual(["Minato Abeabe@example.com"]));
  await user.keyboard("{Backspace}{Backspace}{Backspace}");
  await waitFor(() => expect(names()).toHaveLength(3));
  await new Promise((resolve) => setTimeout(resolve, 250));
  expect(asked).toEqual(["public:mi"]);
});

test("an incomplete answer is asked for again, and the older request stopped", async () => {
  isComplete = false;
  hold = true;
  const user = userEvent.setup();
  const field = open();
  await user.type(field, "@mi");
  await waitFor(() => expect(held.map(({ q }) => q)).toEqual(["mi"]));
  await user.keyboard("n");
  await waitFor(() => expect(held.map(({ q }) => q)).toEqual(["mi", "min"]));
  expect(held[0]!.signal.aborted).toBe(true);
  expect(held[1]!.signal.aborted).toBe(false);
  act(() => held[1]!.answer());
  await waitFor(() => expect(names()).toHaveLength(2));

  // Leaving the name stops it too.
  await user.keyboard("a");
  await waitFor(() => expect(held).toHaveLength(3));
  await user.keyboard("{Enter}");
  await waitFor(() => expect(held[2]!.signal.aborted).toBe(true));
});

test("an internal note never offers people from the list for replies", async () => {
  const user = userEvent.setup();
  const field = open();
  await user.type(field, "@mi");
  await screen.findByRole("listbox");
  await user.click(screen.getByRole("radio", { name: "Internal note" }));
  hold = true;
  await user.type(screen.getByRole("textbox"), "r");
  await waitFor(() => expect(asked).toEqual(["public:mi", "internal:mir"]));
  expect(screen.queryByRole("listbox")).toBeNull();
});
