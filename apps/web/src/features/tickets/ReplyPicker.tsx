import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { api, unwrap, type Schemas } from "../../api";
import { Button, control, Dialog, Field, Loaded } from "../../components/ui";

type Reply = Schemas["RenderedReply"];

function ReplyList({ replies, onPick }: { replies: Reply[]; onPick: (reply: Reply) => void }) {
  const { t } = useTranslation();
  const listId = useId();
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const search = useRef<HTMLInputElement>(null);
  // It only appears once the replies are loaded, when the dialog has long chosen what to focus.
  useEffect(() => search.current?.focus(), []);
  const words = q.toLowerCase().split(/\s+/);
  const found = replies.filter((reply) => {
    const content = `${reply.title}\n${reply.text}`.toLowerCase();
    return words.every((word) => content.includes(word));
  });
  const optionId = (index: number) => `${listId}-${index}`;
  const moveTo = (index: number) => {
    if (found.length === 0) return;
    const next = (index + found.length) % found.length;
    setActive(next);
    document.getElementById(optionId(next))?.scrollIntoView({ block: "nearest" });
  };
  return (
    <>
      <Field label={t("automation.replies.search")} hint={t("automation.replies.searchHint")}>
        {(ids) => (
          <input
            {...ids}
            ref={search}
            type="search"
            role="combobox"
            aria-expanded="true"
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={found[active] && optionId(active)}
            autoComplete="off"
            className={control}
            value={q}
            maxLength={200}
            onChange={(event) => {
              setQ(event.target.value);
              setActive(0);
            }}
            onKeyDown={(event) => {
              if (event.key === "ArrowDown") moveTo(active + 1);
              else if (event.key === "ArrowUp") moveTo(active - 1);
              else if (event.key === "Enter") {
                // While a word is being composed, Enter belongs to the input method.
                if (found[active] && !event.nativeEvent.isComposing) onPick(found[active]);
              } else return;
              // Enter would also send the form around this.
              event.preventDefault();
            }}
          />
        )}
      </Field>
      <ul
        id={listId}
        role="listbox"
        aria-label={t("automation.replies.title")}
        className="max-h-72 overflow-y-auto rounded border border-line empty:hidden"
      >
        {found.map((reply, index) => (
          // The keyboard is handled by the input, which keeps the focus.
          <li
            key={reply.id}
            id={optionId(index)}
            role="option"
            aria-selected={index === active}
            className={`cursor-pointer border-l-4 px-3 py-2 text-sm wrap-anywhere ${
              index === active ? "border-accent bg-canvas" : "border-transparent"
            }`}
            onMouseMove={() => setActive(index)}
            onClick={() => onPick(reply)}
          >
            <span className="font-medium">{reply.title}</span>
            {reply.is_personal && (
              <span className="text-xs text-muted"> · {t("automation.replies.personal")}</span>
            )}
            <span className="line-clamp-2 text-xs text-muted">{reply.text}</span>
          </li>
        ))}
      </ul>
      <p role="status" className="text-sm text-muted empty:hidden">
        {found.length === 0 && t("automation.replies.none")}
      </p>
    </>
  );
}

/** A button that inserts a canned reply into the text of the form around it, where the caret is. */
export function ReplyPicker({ ticketKey: key }: { ticketKey: string }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const picked = useRef<string | null>(null);
  const replies = useQuery({
    queryKey: ["canned-replies", "ticket", key],
    queryFn: () =>
      unwrap(api.GET("/api/v1/tickets/{key}/canned-replies", { params: { path: { key } } })),
    enabled: open,
    // They contain the values of the ticket, which can change at any time.
    staleTime: 0,
    gcTime: 0,
  });

  useEffect(() => {
    const text = picked.current;
    const textarea = button.current?.form?.querySelector("textarea");
    if (open || text === null || !textarea) return;
    picked.current = null;
    // Not at once: closing the dialog gives the focus back to the button, and React would move the
    // caret if the text changed while it is still rendering.
    setTimeout(() => {
      textarea.focus();
      textarea.setRangeText(text, textarea.selectionStart, textarea.selectionEnd, "end");
      // React does not notice changes by scripts.
      textarea.dispatchEvent(new Event("input", { bubbles: true }));
    });
  }, [open]);

  return (
    <>
      <Button ref={button} aria-haspopup="dialog" onClick={() => setOpen(true)}>
        {t("automation.replies.insert")}
      </Button>
      {open && (
        <Dialog title={t("automation.replies.title")} onClose={() => setOpen(false)}>
          {/* Keys pressed here must not send the form around it. */}
          <div className="space-y-4" onKeyDown={(event) => event.stopPropagation()}>
            <Loaded query={replies}>
              {(data) => (
                <ReplyList
                  replies={data}
                  onPick={(reply) => {
                    picked.current = reply.text;
                    setOpen(false);
                  }}
                />
              )}
            </Loaded>
            <div className="flex items-center justify-between gap-3">
              <Link to="/agent/replies" className="text-sm text-accent underline">
                {t("automation.replies.manage")}
              </Link>
              <Button onClick={() => setOpen(false)}>{t("common.cancel")}</Button>
            </div>
          </div>
        </Dialog>
      )}
    </>
  );
}
