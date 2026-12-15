import { useQuery } from "@tanstack/react-query";
import { useLocation } from "@tanstack/react-router";
import type { TFunction } from "i18next";
import { useEffect, useRef, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { api, meQuery, unwrap, type Schemas } from "../../api";
import { Markdown } from "../../components/Markdown";
import { Time } from "../../components/Time";
import { Loaded } from "../../components/ui";
import { levels, priorities } from "./shared";

type Comment = Schemas["CommentOut"];
type Attachment = Schemas["AttachmentOut"];
type HistoryEntry = Schemas["HistoryEntryOut"];
type FieldChange = Schemas["FieldChange"];

/** Customers have no live updates. Their pages look for news when opened and regularly. */
export const customerRefresh = { staleTime: 0, refetchInterval: 30_000 };

export type TimelineItem =
  | { kind: "comment"; entry: Comment }
  | { kind: "attachment"; entry: Attachment }
  | { kind: "history"; entry: HistoryEntry };

/** Everything that happened to a ticket, oldest first. */
export function mergeTimeline(
  comments: Comment[],
  attachments: Attachment[],
  history: HistoryEntry[],
): TimelineItem[] {
  const items: TimelineItem[] = [
    ...history.map((entry) => ({ kind: "history" as const, entry })),
    ...comments.map((entry) => ({ kind: "comment" as const, entry })),
    ...attachments.map((entry) => ({ kind: "attachment" as const, entry })),
  ];
  return items.sort((a, b) => Date.parse(a.entry.created_at) - Date.parse(b.entry.created_at));
}

const fieldLabels = {
  title: "ticket.title",
  description: "ticket.description",
  type: "ticket.type",
  status: "ticket.status",
  priority: "ticket.priority",
  impact: "ticket.impact",
  urgency: "ticket.urgency",
  assignee: "ticket.assignee",
  team: "ticket.team",
} as const;

function describeValue(t: TFunction, field: string, value: string | null): string {
  if (value === null) return t("timeline.nothing");
  const priority = field === "priority" && priorities.find((option) => option === value);
  if (priority) return t(`priorities.${priority}`);
  const level =
    (field === "impact" || field === "urgency") && levels.find((option) => option === value);
  if (level) return t(`levels.${level}`);
  return value;
}

export function describeChange(t: TFunction, { field, old, new: next }: FieldChange): string {
  const name =
    field in fieldLabels
      ? t(fieldLabels[field as keyof typeof fieldLabels]).toLocaleLowerCase()
      : field.replace(/^custom:/, "");
  if (field === "title" || field === "description") return t("timeline.edited", { field: name });
  return t("timeline.changed", {
    field: name,
    old: describeValue(t, field, old),
    new: describeValue(t, field, next),
  });
}

export function formatSize(bytes: number, locale: string): string {
  const [value, unit] =
    bytes < 1024 * 1024 ? [bytes / 1024, "kilobyte"] : [bytes / 1024 / 1024, "megabyte"];
  return new Intl.NumberFormat(locale, {
    style: "unit",
    unit,
    maximumFractionDigits: 1,
  }).format(value);
}

/** A comment or file. Internal ones have a label and another colour. */
function Entry({
  entry,
  internalLabel,
  children,
}: {
  entry: Comment | Attachment;
  internalLabel: string;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const internal = entry.visibility === "internal";
  return (
    <li
      // Where notifications lead to.
      id={`comment-${entry.id}`}
      tabIndex={-1}
      className={`rounded border p-3 ${internal ? "border-note-line bg-note" : "border-line bg-surface"}`}
    >
      <p className="mb-2 flex flex-wrap gap-x-2 text-xs text-muted">
        <span className="font-semibold text-ink">{entry.author_name ?? entry.author.name}</span>
        {entry.author_name && <span>{t("timeline.via", { name: entry.author.name })}</span>}
        <Time value={entry.created_at} />
        {internal && <span className="font-semibold text-warning">{internalLabel}</span>}
      </p>
      {children}
    </li>
  );
}

function AttachmentLink({ file }: { file: Attachment }) {
  const { i18n } = useTranslation();
  const url = `/api/v1/attachments/${file.id}/content`;
  return (
    <a href={url} download={file.filename} className="inline-block text-sm wrap-anywhere">
      {file.is_image && (
        <img
          src={url}
          alt=""
          loading="lazy"
          className="mb-2 max-h-64 rounded border border-line object-contain"
        />
      )}
      <span className="text-accent underline">{file.filename}</span>{" "}
      <span className="text-muted">({formatSize(file.size, i18n.language)})</span>
    </a>
  );
}

/** Shows the comment that the address asks for, once it is there. */
function useScrollToComment(items: TimelineItem[] | undefined) {
  const hash = useLocation({ select: (location) => location.hash });
  const shown = useRef("");
  useEffect(() => {
    if (!hash.startsWith("comment-")) shown.current = "";
    else if (hash !== shown.current) {
      const element = document.getElementById(hash);
      if (!element) return;
      shown.current = hash; // Not again when something is added.
      element.scrollIntoView?.({ block: "center" });
      element.focus({ preventScroll: true });
    }
  }, [hash, items]);
}

/** For customers it has no changes, and is refreshed regularly instead of live. */
export function Timeline({ ticketKey: key, isStaff }: { ticketKey: string; isStaff: boolean }) {
  const { t } = useTranslation();
  const timeline = useQuery({
    queryKey: ["ticket", key, "timeline"],
    queryFn: async () => {
      const options = { params: { path: { key } } };
      return mergeTimeline(
        ...(await Promise.all([
          unwrap(api.GET("/api/v1/tickets/{key}/comments", options)),
          unwrap(api.GET("/api/v1/tickets/{key}/attachments", options)),
          isStaff ? unwrap(api.GET("/api/v1/tickets/{key}/history", options)) : [],
        ])),
      );
    },
    ...(isStaff ? {} : customerRefresh),
  });
  const myId = useQuery(meQuery).data?.id;
  useScrollToComment(timeline.data);

  return (
    <Loaded query={timeline}>
      {(items) => (
        <ol className="space-y-3">
          {items.map(({ kind, entry }) => {
            if (kind === "comment") {
              return (
                <Entry key={entry.id} entry={entry} internalLabel={t("timeline.internal")}>
                  <Markdown readerId={myId}>{entry.body}</Markdown>
                </Entry>
              );
            }
            if (kind === "attachment") {
              return (
                <Entry key={entry.id} entry={entry} internalLabel={t("timeline.internalFile")}>
                  <AttachmentLink file={entry} />
                </Entry>
              );
            }
            const changes = entry.changes.map((change) => describeChange(t, change));
            return (
              <li key={entry.id} className="px-3 text-xs text-muted wrap-anywhere">
                <span className="font-semibold">{entry.actor.name}</span>{" "}
                {changes.length > 0 ? changes.join(", ") : t("timeline.created")}{" "}
                <Time value={entry.created_at} />
              </li>
            );
          })}
        </ol>
      )}
    </Loaded>
  );
}
