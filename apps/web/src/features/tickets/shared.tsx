import { useTranslation } from "react-i18next";
import type { Schemas } from "../../api";

export type Status = Schemas["Status"];
export type Priority = Schemas["Priority"];
export type TicketType = Schemas["TicketType"];

export const statuses: Status[] = ["new", "open", "waiting", "resolved", "closed"];
export const priorities: Priority[] = ["urgent", "high", "normal", "low"];
export const types: TicketType[] = ["incident", "request"];

const statusColors: Record<Status, string> = {
  new: "text-accent",
  open: "text-accent",
  waiting: "text-warning",
  resolved: "text-ok",
  closed: "text-muted",
};

export function StatusLabel({ status }: { status: Status }) {
  const { t } = useTranslation();
  return (
    <span
      className={`rounded-full border px-2 py-0.5 text-xs whitespace-nowrap ${statusColors[status]}`}
    >
      {t(`statuses.${status}`)}
    </span>
  );
}

const priorityColors: Record<Priority, string> = {
  urgent: "font-semibold text-danger",
  high: "text-warning",
  normal: "",
  low: "text-muted",
};

export function PriorityLabel({ priority }: { priority: Priority }) {
  const { t } = useTranslation();
  return <span className={priorityColors[priority]}>{t(`priorities.${priority}`)}</span>;
}
