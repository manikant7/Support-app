import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import {
  api,
  catalogQuery,
  customerFieldsQuery,
  meQuery,
  ticketQuery,
  unwrap,
  type Schemas,
  type Ticket,
} from "../../api";
import { formatCustomField } from "../../components/CustomFields";
import { Markdown } from "../../components/Markdown";
import { Time } from "../../components/Time";
import { Button, control, Loaded, primaryLink, tabLink, text } from "../../components/ui";
import { Composer } from "../tickets/Composer";
import { StatusLabel, type StatusCategory } from "../tickets/shared";
import { customerRefresh, Timeline } from "../tickets/Timeline";

type Item = Schemas["CatalogItemOut"];

/** Everything that can be asked for, by category. `other` is one more choice at the end. */
function Catalog({ other }: { other?: ReactNode }) {
  const { t } = useTranslation();
  const show = (items: Item[]) => {
    if (items.length === 0 && !other) return <p className="text-muted">{t("catalog.empty")}</p>;
    const categories = [...new Set(items.map((item) => item.category))];
    return (
      <div className="space-y-6">
        {categories.map((category) => (
          <section key={category} className="space-y-2">
            <h3 className="text-sm font-semibold text-muted">
              {category || t("catalog.noCategory")}
            </h3>
            <ul className="grid gap-3 sm:grid-cols-2">
              {items
                .filter((item) => item.category === category)
                .map((item) => (
                  <li
                    key={item.id}
                    className="relative rounded border border-line bg-surface p-4 hover:border-line-strong"
                  >
                    <Link
                      to="/catalog/$id"
                      params={{ id: item.id }}
                      className="font-medium text-accent wrap-anywhere after:absolute after:inset-0"
                    >
                      {item.name}
                    </Link>
                    {item.summary && (
                      <p className="mt-1 text-sm text-muted wrap-anywhere">{item.summary}</p>
                    )}
                  </li>
                ))}
            </ul>
          </section>
        ))}
        {other}
      </div>
    );
  };
  return <Loaded query={useQuery(catalogQuery)}>{show}</Loaded>;
}

/** The catalogue for staff, who can ask for things too. */
export function CatalogPage() {
  const { t } = useTranslation();
  const isCustomer = useQuery(meQuery).data?.role === "customer";
  return (
    <div className="space-y-6">
      <title>{`${t("catalog.title")} · ${t("app.name")}`}</title>
      <h1 className="text-2xl font-semibold">{t("catalog.title")}</h1>
      <h2 className="sr-only">{t("catalog.choose")}</h2>
      <Catalog other={isCustomer ? <OtherRequest /> : undefined} />
    </div>
  );
}

function OtherRequest() {
  const { t } = useTranslation();
  return (
    <p className="text-sm">
      {t("portal.otherHint")}{" "}
      <Link to="/portal/new" className="text-accent underline">
        {t("portal.other")}
      </Link>
    </p>
  );
}

export function PortalPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  return (
    <div className="space-y-10">
      <title>{`${t("portal.title")} · ${t("app.name")}`}</title>
      <div className="space-y-4">
        <h1 className="text-2xl font-semibold">{t("portal.title")}</h1>
        <form
          role="search"
          className="flex max-w-xl gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            const q = text(new FormData(event.currentTarget), "q").trim();
            void navigate({ to: "/articles", search: { q: q || undefined } });
          }}
        >
          <input
            type="search"
            name="q"
            aria-label={t("articles.search")}
            placeholder={t("articles.search")}
            maxLength={200}
            className={control}
          />
          <Button type="submit">{t("common.search")}</Button>
        </form>
      </div>
      <section aria-labelledby="catalog" className="space-y-4">
        <h2 id="catalog" className="text-lg font-semibold">
          {t("portal.askFor")}
        </h2>
        <Catalog other={<OtherRequest />} />
      </section>
      <section aria-labelledby="recent" className="space-y-4">
        <h2 id="recent" className="text-lg font-semibold">
          {t("portal.openRequests")}
        </h2>
        <RequestList view="open" />
      </section>
    </div>
  );
}

export const requestViews = ["open", "done", "all"] as const;
type RequestView = (typeof requestViews)[number];

export interface RequestsSearch {
  view?: RequestView;
}

const viewStatuses: Record<RequestView, StatusCategory[] | undefined> = {
  open: ["new", "open", "waiting"],
  done: ["resolved", "closed"],
  all: undefined,
};

function RequestList({ view }: { view: RequestView }) {
  const { t } = useTranslation();
  const myId = useQuery(meQuery).data?.id;
  const status = viewStatuses[view];
  const requests = useInfiniteQuery({
    queryKey: ["tickets", { status }],
    queryFn: ({ pageParam }) =>
      unwrap(api.GET("/api/v1/tickets", { params: { query: { status, cursor: pageParam } } })),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    ...customerRefresh,
  });
  return (
    <div className="space-y-4">
      <Loaded query={requests}>
        {(data) => {
          const items = data.pages.flatMap((page) => page.items);
          if (items.length === 0) return <p className="text-muted">{t("portal.noRequests")}</p>;
          return (
            <ul className="divide-y divide-line rounded border border-line bg-surface">
              {items.map((item) => (
                <li
                  key={item.key}
                  className="relative flex items-center gap-3 px-4 py-3 hover:bg-canvas"
                >
                  <div className="mr-auto min-w-0">
                    <Link
                      to="/portal/requests/$key"
                      params={{ key: item.key }}
                      className="block truncate text-sm font-medium after:absolute after:inset-0"
                    >
                      {item.title}
                    </Link>
                    <p className="text-xs text-muted">
                      {item.key}
                      {item.requester.id !== myId && ` · ${item.requester.name}`} ·{" "}
                      {t("portal.updated")} <Time value={item.updated_at} />
                    </p>
                  </div>
                  <span className="max-w-[40%] shrink-0">
                    <StatusLabel status={item.status} />
                  </span>
                </li>
              ))}
            </ul>
          );
        }}
      </Loaded>
      {requests.hasNextPage && (
        <Button
          disabled={requests.isFetchingNextPage}
          onClick={() => void requests.fetchNextPage()}
        >
          {t("inbox.more")}
        </Button>
      )}
    </div>
  );
}

const requestsRoute = getRouteApi("/signed-in/portal/requests");

export function RequestsPage() {
  const { t } = useTranslation();
  const { view = "open" } = requestsRoute.useSearch();
  return (
    <div className="space-y-4">
      <title>{`${t("portal.requests")} · ${t("app.name")}`}</title>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">{t("portal.requests")}</h1>
        <Link to="/catalog" className={primaryLink}>
          {t("portal.newRequest")}
        </Link>
      </div>
      <nav
        aria-label={t("inbox.views")}
        className="flex flex-wrap gap-x-5 gap-y-1 border-b border-line"
      >
        {requestViews.map((option) => (
          <Link
            key={option}
            to="/portal/requests"
            search={{ view: option }}
            aria-current={option === view ? "page" : undefined}
            className={tabLink(option === view)}
          >
            {t(`portal.views.${option}`)}
          </Link>
        ))}
      </nav>
      <RequestList key={view} view={view} />
    </div>
  );
}

function RequestFields({ request }: { request: Ticket }) {
  const { t, i18n } = useTranslation();
  const fields = useQuery(customerFieldsQuery(request.key.split("-")[0] ?? "")).data ?? [];
  const shown = fields.flatMap((field) => {
    const value = formatCustomField(t, i18n.language, field, request.custom_fields[field.id]);
    return value === null ? [] : [{ field, value }];
  });
  if (shown.length === 0) return null;
  return (
    <dl className="grid gap-3 text-sm sm:grid-cols-3">
      {shown.map(({ field, value }) => (
        <div key={field.id}>
          <dt className="text-xs text-muted">{field.name}</dt>
          <dd className="wrap-anywhere">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

const requestRoute = getRouteApi("/signed-in/portal/requests/$key");

export function RequestPage() {
  const { t } = useTranslation();
  const { key } = requestRoute.useParams();
  const request = useQuery({ ...ticketQuery(key), ...customerRefresh });
  return (
    <div className="max-w-3xl space-y-4">
      <p className="text-sm text-muted">
        <Link to="/portal/requests" className="text-accent underline">
          {t("portal.requests")}
        </Link>{" "}
        / {key}
      </p>
      <Loaded query={request} messages={{ 404: t("portal.notFound") }}>
        {(data) => (
          <div key={data.key} className="space-y-8">
            <title>{`${data.key} ${data.title}`}</title>
            <div className="space-y-4">
              <h1 className="text-2xl font-semibold wrap-anywhere">{data.title}</h1>
              <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
                <StatusLabel status={data.status} />
                <span className="text-muted">{t(`portal.states.${data.status.category}`)}</span>
              </p>
              <p className="text-xs text-muted">
                {t("portal.sentBy", { name: data.requester.name })} <Time value={data.created_at} />
              </p>
              {data.description && <Markdown>{data.description}</Markdown>}
              <RequestFields request={data} />
            </div>
            <section aria-labelledby="messages" className="space-y-4">
              <h2 id="messages" className="font-semibold">
                {t("portal.messages")}
              </h2>
              <Timeline ticketKey={data.key} isStaff={false} />
              {data.status.category !== "closed" && (
                <Composer ticketKey={data.key} isStaff={false} />
              )}
            </section>
          </div>
        )}
      </Loaded>
    </div>
  );
}
