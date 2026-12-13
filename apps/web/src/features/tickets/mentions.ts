/* Mentions in a plain text field.
 *
 * The text holds what people see, such as "@Mina Park". Who that is stays in a small list beside it,
 * and only when the text is sent do the names become links that contain IDs. While someone types,
 * only a few characters before the caret are looked at, however long the text is.
 */

import type { Schemas } from "../../api";

type Person = Schemas["Mentionable"];

/** Someone who was chosen. `label` is their name, which is made unique within the text. */
export interface Mention {
  id: string;
  label: string;
}

/** How far an @ can be from the caret. */
export const LOOK_BACK = 50;
/** How far a block of code can have begun before an @. Only looked at once for each @. */
export const CODE_LOOK_BACK = 2_000;
const MAX_WORDS = 3;
/** Same as in `person_words` in the database. */
const separators = /[\s.\-_'(),/+"&@]+/;
const letter = /[\p{L}\p{M}\p{N}_]/u;

/** Where a name is being typed, and what there is of it so far. */
export interface Trigger {
  /** Position of the @. */
  start: number;
  query: string;
}

/**
 * Finds the @ that the caret is behind. `read(start, end)` returns a part of the text, and is never
 * asked for more than a few characters.
 */
export function findTrigger(
  read: (start: number, end: number) => string,
  caret: number,
  chosen: readonly Mention[],
): Trigger | null {
  const from = Math.max(0, caret - LOOK_BACK - 1);
  const before = read(from, caret);
  const at = before.lastIndexOf("@");
  // At the start of the window, what comes before the @ is unknown.
  if (at === -1 || (at === 0 && from > 0)) return null;
  const query = before.slice(at + 1);
  if (/\n|^\s|\s{2}/.test(query) || query.split(/\s/).length > MAX_WORDS) return null;
  // An email address, a path, or an escaped character.
  if (at > 0 && !/[\s([{"'*>~,;:—–]/.test(before.charAt(at - 1))) return null;
  const line = before.slice(before.lastIndexOf("\n", at) + 1, at);
  if (line.split("`").length % 2 === 0) return null;
  const isDone = chosen.some(
    ({ label }) => query.startsWith(label) && !letter.test(query.charAt(label.length)),
  );
  return isDone ? null : { start: from + at, query };
}

/** Whether a text ends inside a block of code. It may begin anywhere, so this is a guess if the text
 * was cut off. */
export function endsInCode(text: string): boolean {
  const fences = text.match(/^ {0,3}(?:`{3,}[^`\n]*|~{3,}.*)$/gm);
  return fences !== null && fences.length % 2 === 1;
}

export function words(text: string): string[] {
  return text
    .toLowerCase()
    .split(separators)
    .filter((word) => word !== "");
}

/** The same rule as on the server: every word must begin a word of the name or address. */
export function matches(person: Person, query: string): boolean {
  const own = [...words(person.name), ...words(person.email?.split("@")[0] ?? "")];
  return words(query).every((word) => own.some((candidate) => candidate.startsWith(word)));
}

/** Adds a person to the ones that a text mentions. Someone else with the same name gets a number, so
 * that the text stays clear. */
export function choose(
  text: string,
  chosen: readonly Mention[],
  person: Pick<Person, "id" | "name">,
): { mention: Mention; all: Mention[] } {
  const known = chosen.find(({ id }) => id === person.id);
  // Whoever was deleted from the text gives their name back.
  const kept = chosen.filter((item) => item === known || text.includes(`@${item.label}`));
  if (known) return { mention: known, all: kept };
  const name = person.name.replace(/\s+/g, " ");
  let label = name;
  for (let n = 2; kept.some((item) => item.label === label); n++) label = `${name} (${n})`;
  const mention = { id: person.id, label };
  return { mention, all: [...kept, mention] };
}

const escapeRegExp = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/**
 * The text as it is sent, with links for all names that are still there as they were chosen. A name
 * that was edited is just text. So is one inside code.
 */
export function withLinks(text: string, chosen: readonly Mention[]): string {
  if (chosen.length === 0) return text;
  const ids = new Map(chosen.map(({ id, label }) => [label, id]));
  // The longest first, because "Mina Park" is also how "Mina Park (2)" begins.
  const labels = [...ids.keys()].sort((a, b) => b.length - a.length).map(escapeRegExp);
  const pattern = new RegExp(
    [
      // A block of code, perhaps without an end, and code within a line.
      "^ {0,3}(`{3,}(?![^`\\n]*`)|~{3,})[^]*?(?:^ {0,3}\\1|$(?![^]))",
      "(?<!`)(`{1,9})(?!`)[^\\n]*?(?<!`)\\2(?!`)",
      `(?<![\\p{L}\\p{M}\\p{N}_.@/\\\\])@(${labels.join("|")})(?![\\p{L}\\p{M}\\p{N}_])`,
    ].join("|"),
    "gmu",
  );
  return text.replace(pattern, (whole, _fence, _ticks, label?: string) => {
    const id = label === undefined ? undefined : ids.get(label);
    // The server replaces the name by the real one, and escapes what Markdown would interpret.
    return id ? `[@${label?.replace(/[[\]]/g, "")}](mention:${id})` : whole;
  });
}
