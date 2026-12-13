import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState, type ComponentProps, type KeyboardEvent } from "react";
import { useTranslation } from "react-i18next";
import { api, unwrap, type Schemas } from "../../api";
import { control, Field } from "../../components/ui";
import {
  choose,
  CODE_LOOK_BACK,
  endsInCode,
  findTrigger,
  matches,
  words,
  type Mention,
  type Trigger,
} from "./mentions";

type Person = Schemas["Mentionable"];
type Visibility = Schemas["Visibility"];

const DEBOUNCE_MS = 150;
/** Long enough for typing and correcting one name. */
const CACHE_MS = 60_000;

function useDebounced<T>(value: T): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [value]);
  return settled;
}

/** The answer, if it follows from one to a shorter text that already had everyone. */
function fromCache(client: QueryClient, queryKey: string[], q: string): Person[] | undefined {
  for (let length = q.length; length > 0; length--) {
    const known = client.getQueryData<Schemas["MentionableOut"]>([...queryKey, q.slice(0, length)]);
    if (known?.is_complete) return known.people.filter((person) => matches(person, q));
  }
  return undefined;
}

/** Who can be mentioned and matches what has been typed. Null means that nothing is being typed. */
function usePeople(ticketKey: string, visibility: Visibility, query: string | null): Person[] {
  const client = useQueryClient();
  // Not below "ticket", or every change of the ticket would ask again.
  const queryKey = ["mentionable", ticketKey, visibility];
  const q = query === null ? null : words(query).join(" ");
  const cached = q === null ? undefined : fromCache(client, queryKey, q);
  const settled = useDebounced(q);
  const found = useQuery({
    queryKey: [...queryKey, settled],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET("/api/v1/tickets/{key}/mentionable", {
          params: { path: { key: ticketKey }, query: { q: settled ?? "", visibility } },
          signal, // Stops a request that has been overtaken.
        }),
      ),
    enabled: settled !== null && settled === q && !cached,
    staleTime: CACHE_MS,
    gcTime: CACHE_MS,
    retry: false,
    // Keeps the list still while the next one is on its way, but not people who cannot read this.
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[2] === visibility ? previous : undefined,
  });
  if (q === null) return [];
  return cached ?? found.data?.people.filter((person) => matches(person, q)) ?? [];
}

/**
 * A text field that suggests people after an @.
 *
 * It stays a text field for screen readers, because a combobox cannot have several lines. The
 * highlighted person is its active descendant, and the number of people is announced.
 */
export function MentionField({
  ticketKey,
  visibility,
  label,
  value,
  chosen,
  onChange,
  onChoose,
  ...props
}: {
  ticketKey: string;
  visibility: Visibility;
  label: string;
  value: string;
  chosen: Mention[];
  onChange: (value: string) => void;
  onChoose: (chosen: Mention[]) => void;
} & Omit<ComponentProps<"textarea">, "value" | "onChange">) {
  const { t } = useTranslation();
  const field = useRef<HTMLTextAreaElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const listId = useId();
  const [trigger, setTrigger] = useState<Trigger | null>(null);
  const [highlighted, setHighlighted] = useState(0);
  /** Position of an @ that needs no suggestions: they were closed, or it is code. */
  const ignored = useRef<number | null>(null);

  const people = usePeople(ticketKey, visibility, trigger?.query ?? null);
  const isOpen = trigger !== null && people.length > 0;
  const active = Math.min(highlighted, people.length - 1);

  useEffect(() => {
    if (isOpen) list.current?.scrollIntoView?.({ block: "nearest" });
  }, [isOpen]);

  const look = (element: HTMLTextAreaElement) => {
    const caret = element.selectionStart;
    const next =
      caret === element.selectionEnd
        ? findTrigger((start, end) => element.value.slice(start, end), caret, chosen)
        : null;
    if (next?.start !== ignored.current) ignored.current = null;
    if (next && next.start !== trigger?.start && ignored.current === null) {
      const before = element.value.slice(Math.max(0, next.start - CODE_LOOK_BACK), next.start);
      if (endsInCode(before)) ignored.current = next.start;
    }
    const shown = ignored.current === null ? next : null;
    if (shown?.start === trigger?.start && shown?.query === trigger?.query) return;
    setTrigger(shown);
    setHighlighted(0);
  };

  const pick = (person: Person | undefined) => {
    const element = field.current;
    if (!element || !trigger || !person) return;
    const caret = element.selectionStart;
    const { mention, all } = choose(element.value, chosen, person);
    const space = element.value.charAt(caret) === " " ? "" : " ";
    // Keeps the caret where it belongs, which setting the whole value would not.
    element.setRangeText(`@${mention.label}${space}`, trigger.start, caret, "end");
    element.focus();
    setTrigger(null);
    onChoose(all);
    onChange(element.value);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    // Keys belong to the input method while it composes a character. Safari only says so with 229.
    if (!isOpen || event.nativeEvent.isComposing || event.keyCode === 229) return;
    if (event.ctrlKey || event.metaKey) {
      if (event.key === "Enter") setTrigger(null); // The form sends it.
      return;
    }
    if (event.altKey || event.shiftKey) return;
    if (event.key === "ArrowDown") setHighlighted((active + 1) % people.length);
    else if (event.key === "ArrowUp") setHighlighted((active || people.length) - 1);
    else if (event.key === "Enter" || event.key === "Tab") pick(people[active]);
    else if (event.key === "Escape") {
      ignored.current = trigger.start;
      setTrigger(null);
    } else return;
    event.preventDefault();
    event.stopPropagation();
  };

  return (
    <div className="relative">
      <Field label={label} hint={t("notifications.mentions.hint")}>
        {(ids) => (
          <textarea
            {...ids}
            ref={field}
            className={control}
            value={value}
            aria-autocomplete="list"
            aria-haspopup="listbox"
            aria-controls={isOpen ? listId : undefined}
            aria-activedescendant={isOpen ? `${listId}-${active}` : undefined}
            onChange={(event) => {
              onChange(event.target.value);
              look(event.target);
            }}
            // The caret moved. That can end a mention, but only typing begins one.
            onSelect={(event) => trigger && look(event.currentTarget)}
            onBlur={() => setTrigger(null)}
            onKeyDown={onKeyDown}
            {...props}
          />
        )}
      </Field>
      {/* Not role="status", which would announce pages as loading. */}
      <p aria-live="polite" className="sr-only">
        {isOpen && t("notifications.mentions.found", { count: people.length })}
      </p>
      {isOpen && (
        <ul
          ref={list}
          id={listId}
          role="listbox"
          aria-label={t("notifications.mentions.people")}
          className="absolute inset-x-0 top-full z-10 max-w-md scroll-my-2 rounded border border-line-strong bg-surface py-1 shadow-lg"
        >
          {people.map((person, index) => (
            <li
              key={person.id}
              id={`${listId}-${index}`}
              role="option"
              aria-selected={index === active}
              // The field keeps the focus, also when someone taps.
              onMouseDown={(event) => event.preventDefault()}
              onMouseMove={() => setHighlighted(index)}
              onClick={() => pick(person)}
              className={`flex cursor-pointer flex-wrap items-baseline gap-x-2 border-l-4 px-3 py-2 text-sm wrap-anywhere ${
                index === active ? "border-accent bg-canvas" : "border-transparent"
              }`}
            >
              <span className="font-medium">{person.name}</span>
              {person.email && <span className="text-xs text-muted">{person.email}</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
