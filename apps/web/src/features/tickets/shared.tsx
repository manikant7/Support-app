import { useTranslation } from "react-i18next";
import type { Schemas } from "../../api";
import { formatMinutes } from "../../components/duration";
import { formatTime, Time, useNow } from "../../components/Time";

export type Status = Schemas["StatusOut"];
export type StatusCategory = Schemas["StatusCategory"];
export type Priority = Schemas["Priority"];
export type Level = Schemas["Level"];
type Timer = Schemas["TimerOut"];

export const categories: StatusCategory[] = ["new", "open", "waiting", "resolved", "closed"];
export const priorities: Priority[] = ["urgent", "high", "normal", "low"];
export const levels: Level[] = ["high", "medium", "low"];

const statusColors: Record<StatusCategory, string> = {
  new: "text-accent",
  open: "text-accent",
  waiting: "text-warning",
  resolved: "text-ok",
  closed: "text-muted",
};

export function StatusLabel({ status }: { status: Status }) {
  return (
    <span
      title={status.name}
      className={`inline-block max-w-full truncate rounded-full border px-2 py-0.5 align-middle text-xs ${statusColors[status.category]}`}
    >
      {status.name}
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

const SOON_MS = 60 * 60 * 1000;

/** How a service level stands: due, overdue, paused, met or missed. */
export function TimerLabel({ timer }: { timer: Timer }) {
  const { t } = useTranslation();
  const now = useNow();
  if (timer.due_at) {
    // The page may have been open since before it became due.
    const left = Date.parse(timer.due_at) - now;
    if (timer.state === "breached" || left < 0) {
      return (
        <span className="font-semibold text-danger">
          {t("timer.overdue")} <Time value={timer.due_at} />
        </span>
      );
    }
    return (
      <span className={left < SOON_MS ? "font-semibold text-warning" : ""}>
        {t("timer.due")} <Time value={timer.due_at} />
      </span>
    );
  }
  if (timer.state === "paused") {
    const left = formatMinutes(t, Math.floor(timer.remaining_seconds / 60));
    return <span className="text-muted">{t("timer.paused", { left })}</span>;
  }
  return timer.state === "met" ? (
    <span className="text-ok">{t("timer.met")}</span>
  ) : (
    <span className="text-danger">{t("timer.missed")}</span>
  );
}

/** Only what is due next, for lists. Empty if nothing is. */
export function NextDue({ timers }: { timers: Timer[] }) {
  const { t, i18n } = useTranslation();
  const now = useNow();
  const next = timers
    .filter((timer) => timer.due_at !== null)
    .sort((a, b) => Date.parse(a.due_at ?? "") - Date.parse(b.due_at ?? ""))[0];
  if (!next?.due_at) {
    const paused = timers.some((timer) => timer.state === "paused");
    return paused ? <span className="text-muted">{t("timer.pausedShort")}</span> : null;
  }
  const left = Date.parse(next.due_at) - now;
  const color = left < 0 ? "font-semibold text-danger" : left < SOON_MS ? "text-warning" : "";
  return (
    <time
      dateTime={next.due_at}
      title={`${t(`timer.metrics.${next.metric}`)}: ${new Date(next.due_at).toLocaleString(i18n.language)}`}
      className={color}
    >
      {left < 0 && `${t("timer.overdueShort")} `}
      {formatTime(next.due_at, i18n.language)}
    </time>
  );
}
