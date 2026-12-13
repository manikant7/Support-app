import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { api, unwrap } from "../../api";
import { customerRefresh } from "../tickets/Timeline";

/** The server counts no further. */
const MANY = 100;

/** Leads to the notifications, and shows how many are unread. Staff have live updates. */
export function NotificationBell({ isStaff }: { isStaff: boolean }) {
  const { t } = useTranslation();
  const count = useQuery({
    queryKey: ["notifications", "unread"],
    queryFn: () => unwrap(api.GET("/api/v1/notifications/unread")),
    ...(isStaff ? {} : customerRefresh),
  });
  const unread = count.data?.unread ?? 0;
  const label =
    unread === 0
      ? t("notifications.title")
      : unread < MANY
        ? t("notifications.bell", { count: unread })
        : t("notifications.bellMany");
  return (
    <Link
      to="/notifications"
      aria-label={label}
      className="relative rounded p-1.5 hover:bg-canvas"
      activeProps={{ className: "text-accent" }}
    >
      <svg viewBox="0 0 24 24" aria-hidden="true" className="size-5 fill-none stroke-current">
        <path
          d="M6 10a6 6 0 0 1 12 0c0 6 2.5 7 2.5 7h-17S6 16 6 10M10 20.5a2.2 2.2 0 0 0 4 0"
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
      {unread > 0 && (
        <span
          aria-hidden="true"
          className="absolute -top-1 left-4 rounded-full bg-accent px-1.5 text-xs font-semibold text-on-accent"
        >
          {unread < MANY ? unread : t("notifications.many")}
        </span>
      )}
    </Link>
  );
}
