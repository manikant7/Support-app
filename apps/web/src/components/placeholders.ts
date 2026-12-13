import { useTranslation } from "react-i18next";

/** What texts of automation and canned replies can contain, as {{ticket.key}}. The server has the
 * same list, and fills them in. */
const placeholders = [
  "ticket.key",
  "ticket.title",
  "ticket.status",
  "ticket.type",
  "project.name",
  "requester.name",
  "customer.name",
  "assignee.name",
  "team.name",
];

/** The first one that does not exist, or null. `more` are allowed in addition. */
export function findUnknownPlaceholder(text: string, more: string[] = []): string | null {
  const known = [...placeholders, ...more];
  for (const [whole, name = ""] of text.matchAll(/\{\{\s*([^{}]*?)\s*\}\}/g)) {
    if (!known.includes(name)) return whole;
  }
  return null;
}

/** Says which ones there are. */
export function usePlaceholderHint(more: string[] = []): string {
  const { t } = useTranslation();
  const list = [...placeholders, ...more].map((name) => `{{${name}}}`).join(", ");
  return t("automation.placeholders", { list });
}
