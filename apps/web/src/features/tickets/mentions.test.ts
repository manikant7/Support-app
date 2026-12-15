import { expect, test, vi } from "vitest";
import {
  choose,
  endsInCode,
  findTrigger,
  LOOK_BACK,
  matches,
  withLinks,
  type Mention,
} from "./mentions";

const id = (n: number) => `00000000-0000-0000-0000-00000000000${n}`;
const mina: Mention = { id: id(1), label: "Mina Park" };
const jonas: Mention = { id: id(2), label: "Jonas" };

/** Finds a trigger in a text where "|" is the caret. */
function at(marked: string, chosen: Mention[] = []) {
  const caret = marked.indexOf("|");
  const text = marked.replace("|", "");
  return findTrigger((start, end) => text.slice(start, end), caret, chosen);
}

test.each([
  ["@|", 0, ""],
  ["@mi|", 0, "mi"],
  ["@mi|na", 0, "mi"],
  ["Hi @Mina Pa|", 3, "Mina Pa"],
  ["Hi @Mina |", 3, "Mina "],
  ["Hi\n@mi|", 3, "mi"],
  ["(@mi|", 1, "mi"],
  ["**@mi|", 2, "mi"],
  ["> @ö|", 2, "ö"],
  ["@박민|", 0, "박민"],
  ["`code` @mi|", 7, "mi"],
  ["mail a@b.example, @mi|", 18, "mi"],
])("a name is being typed in %j", (marked, start, query) => {
  expect(at(marked)).toEqual({ start, query });
});

test.each([
  "|@mi",
  "mi|",
  "mina@example|",
  "mina@|",
  "https://a.example/@mi|",
  "foo_@bar|",
  "\\@mi|",
  "`@mi|",
  "`code` and `@mi|",
  "@ |",
  "@ 5|",
  "@mi\n|",
  "@mina  |",
  "@one two three four|",
])("no name is being typed in %j", (marked) => {
  expect(at(marked)).toBeNull();
});

test("a chosen name needs no more suggestions, until it is edited", () => {
  expect(at("@Mina Park|", [mina])).toBeNull();
  expect(at("@Mina Park |", [mina])).toBeNull();
  expect(at("@Mina Park, hi|", [mina])).toBeNull();
  expect(at("@Mina Par|", [mina])).toEqual({ start: 0, query: "Mina Par" });
  expect(at("@Mina Parker|", [mina])).toEqual({ start: 0, query: "Mina Parker" });
  expect(at("@Mina Park @Jo|", [mina])).toEqual({ start: 11, query: "Jo" });
});

test("only a few characters are read, however long the text is", () => {
  const text = `@${"x".repeat(50_000)} @mi`;
  const read = vi.fn((start: number, end: number) => text.slice(start, end));
  expect(findTrigger(read, text.length, [])).toEqual({ start: 50_002, query: "mi" });
  expect(findTrigger(read, 25_000, [])).toBeNull();
  // Too far away.
  expect(findTrigger(read, LOOK_BACK + 5, [])).toBeNull();
  for (const [start, end] of read.mock.calls) expect(end - start).toBeLessThanOrEqual(51);
  expect(read).toHaveBeenCalledTimes(3);
});

test("what comes before an @ at the edge of those characters counts too", () => {
  const query = "x".repeat(LOOK_BACK - 1);
  expect(at(`${"a ".repeat(40)}@${query}|`)).toEqual({ start: 80, query });
  expect(at(`${"a ".repeat(40)}a@${query}|`)).toBeNull();
});

test("blocks of code are recognised", () => {
  expect(endsInCode("```\n")).toBe(true);
  expect(endsInCode("text\n\n  ```python\nx = 1\n")).toBe(true);
  expect(endsInCode("~~~\n")).toBe(true);
  expect(endsInCode("```\ncode\n```\n")).toBe(false);
  expect(endsInCode("a ``` b\n")).toBe(false);
  expect(endsInCode("```code```\n")).toBe(false);
  expect(endsInCode("")).toBe(false);
});

test("people match by how the words of their name or address begin", () => {
  const person = { id: "1", name: "Jean-Luc O'Brien", email: "j.picard@example.com" };
  for (const query of ["", "jean", "LUC", "brien je", "o'b", "picard", "jean-l"]) {
    expect(matches(person, query), query).toBe(true);
  }
  for (const query of ["ean", "jean x", "example", "car"]) {
    expect(matches(person, query), query).toBe(false);
  }
  expect(matches({ ...person, email: null }, "picard")).toBe(false);
});

test("names become links when the text is sent", () => {
  expect(withLinks("Hi @Mina Park, and @Jonas's team. (@Jonas)", [mina, jonas])).toBe(
    `Hi [@Mina Park](mention:${id(1)}), and [@Jonas](mention:${id(2)})'s team. ([@Jonas](mention:${id(2)}))`,
  );
  expect(withLinks("**@Jonas** @Jonas", [jonas])).toBe(
    `**[@Jonas](mention:${id(2)})** [@Jonas](mention:${id(2)})`,
  );
});

test("names that were edited, deleted or never chosen stay text", () => {
  for (const text of [
    "",
    "Hi @Mina Par",
    "@Mina Parker",
    "@mina park",
    "a@Jonas",
    "@Jonasö",
    "@Ines",
  ]) {
    expect(withLinks(text, [mina, jonas])).toBe(text);
  }
  expect(withLinks("@Jonas", [])).toBe("@Jonas");
});

test("names in code stay text", () => {
  const link = `[@Jonas](mention:${id(2)})`;
  for (const [text, expected] of [
    ["`@Jonas` @Jonas", `\`@Jonas\` ${link}`],
    ["``a ` @Jonas`` @Jonas", `\`\`a \` @Jonas\`\` ${link}`],
    ["```\n@Jonas\n```\n@Jonas", `\`\`\`\n@Jonas\n\`\`\`\n${link}`],
    ["~~~\n@Jonas\n```\n@Jonas", "~~~\n@Jonas\n```\n@Jonas"],
    ["a\n```py\n@Jonas", "a\n```py\n@Jonas"],
    ["it`s @Jonas", `it\`s ${link}`],
    ["it`s\n@Jonas and `x`", `it\`s\n${link} and \`x\``],
  ] as const) {
    expect(withLinks(text, [jonas])).toBe(expected);
  }
});

test("two people with the same name stay apart", () => {
  const first = choose("", [], { id: id(1), name: "Mina Park" });
  expect(first.mention.label).toBe("Mina Park");
  const second = choose("@Mina Park @mi", first.all, { id: id(2), name: "Mina Park" });
  expect(second.mention.label).toBe("Mina Park (2)");
  expect(withLinks("@Mina Park (2) @Mina Park", second.all)).toBe(
    `[@Mina Park (2)](mention:${id(2)}) [@Mina Park](mention:${id(1)})`,
  );
  // The same person again is no one else.
  const text = "@Mina Park @Mina Park (2) @mi";
  expect(choose(text, second.all, { id: id(2), name: "Mina Park" })).toEqual({
    mention: second.mention,
    all: second.all,
  });
  // Once the first is gone, the name is free.
  expect(choose("@mi", first.all, { id: id(2), name: "Mina Park" })).toEqual({
    mention: { id: id(2), label: "Mina Park" },
    all: [{ id: id(2), label: "Mina Park" }],
  });
});

test("names with special characters work", () => {
  const { mention, all } = choose("", [], { id: id(1), name: "A.(b) [c]\\ $1 *\n x" });
  expect(withLinks(`Hi @${mention.label}!`, all)).toBe(`Hi [@A.(b) c\\ $1 * x](mention:${id(1)})!`);
});

test.each(["`", "```\n", "``", "@", "@Jonas ", "` `` ", "~~~x\n", "a` \n```"])(
  "a long text of %j is converted at once",
  (piece) => {
    const started = performance.now();
    withLinks(piece.repeat(50_000 / piece.length), [mina, jonas]);
    expect(performance.now() - started).toBeLessThan(500);
  },
);
