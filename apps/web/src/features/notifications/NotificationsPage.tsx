import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { api, meQuery, unwrap, type Schemas } from "../../api";
import { Time } from "../../components/Time";
import { Button, ErrorAlert, Loaded } from "../../components/ui";
import { customerRefresh } from "../tickets/Timeline";

function Item({
  item,
  isStaff,
  onRead,
}: {
  item: Schemas["NotificationOut"];
  isStaff: boolean;
  onRead: () => void;
}) {
  const { t } = useTranslation();
  const text = t(`notifications.kinds.${item.kind}`, {
    actor: item.actor ?? t("notifications.someone"),
  });
  return (
    <li
      className={`flex flex-wrap items-center gap-x-3 gap-y-2 border-l-4 px-4 py-3 ${
        item.is_read ? "border-l-transparent" : "border-l-accent"
      }`}
    >
      <div className="mr-auto min-w-0 wrap-anywhere">
        <Link
          to={isStaff ? "/agent/tickets/$key" : "/portal/requests/$key"}
          params={{ key: item.ticket_key }}
          hash={item.comment_id ? `comment-${item.comment_id}` : undefined}
          onClick={() => !item.is_read && onRead()}
          className={`text-sm hover:underline ${item.is_read ? "" : "font-semibold"}`}
        >
          {text}: {item.ticket_title}
        </Link>
        <p className="text-xs text-muted">
          {!item.is_read && (
            <span className="font-semibold text-accent">{t("notifications.unread")} · </span>
          )}
          {item.ticket_key} · <Time value={item.created_at} />
        </p>
      </div>
      {!item.is_read && (
        <Button
          aria-label={t("notifications.markReadLabel", { text, key: item.ticket_key })}
          onClick={onRead}
        >
          {t("notifications.markRead")}
        </Button>
      )}
    </li>
  );
}

export function NotificationsPage() {
  const { t } = useTranslation();
  const client = useQueryClient();
  const isStaff = useQuery(meQuery).data?.role !== "customer";
  const query = useInfiniteQuery({
    queryKey: ["notifications", "list"],
    queryFn: ({ pageParam }) =>
      unwrap(api.GET("/api/v1/notifications", { params: { query: { cursor: pageParam } } })),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    ...(isStaff ? {} : customerRefresh),
  });
  const read = useMutation({
    mutationFn: (change: { id: string } | { up_to: string }) =>
      "id" in change
        ? unwrap(
            api.POST("/api/v1/notifications/{notification_id}/read", {
              params: { path: { notification_id: change.id } },
            }),
          )
        : unwrap(api.POST("/api/v1/notifications/read", { body: change })),
    onSettled: () => client.invalidateQueries({ queryKey: ["notifications"] }),
  });
  const items = query.data?.pages.flatMap((page) => page.items) ?? [];
  const latest = items[0];
  return (
    <div className="max-w-3xl space-y-4">
      <title>{`${t("notifications.title")} · ${t("app.name")}`}</title>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">{t("notifications.title")}</h1>
        {latest && (
          <Button
            disabled={read.isPending}
            // Not those that arrive in this moment, because nobody has seen them.
            onClick={() => read.mutate({ up_to: latest.id })}
          >
            {t("notifications.markAllRead")}
          </Button>
        )}
      </div>
      <ErrorAlert error={read.error} />
      <Loaded query={query}>
        {() =>
          items.length === 0 ? (
            <p className="text-muted">{t("notifications.empty")}</p>
          ) : (
            <ul className="divide-y divide-line rounded border border-line bg-surface">
              {items.map((item) => (
                <Item
                  key={item.id}
                  item={item}
                  isStaff={isStaff}
                  onRead={() => read.mutate({ id: item.id })}
                />
              ))}
            </ul>
          )
        }
      </Loaded>
      {query.hasNextPage && (
        <Button disabled={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
          {t("notifications.more")}
        </Button>
      )}
    </div>
  );
}
