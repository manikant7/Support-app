import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import {
  api,
  projectConfigQuery,
  projectsQuery,
  teamsQuery,
  unwrap,
  type Schemas,
} from "../../api";
import { Time } from "../../components/Time";
import { Button, Loaded, primaryLink, SelectField, tabLink } from "../../components/ui";
import {
  NextDue,
  priorities,
  PriorityLabel,
  StatusLabel,
  type Priority,
  type StatusCategory,
} from "./shared";

export const views = ["mine", "unassigned", "open", "done", "all"] as const;
export const sorts = ["updated", "created", "priority", "due"] as const;

export interface InboxSearch {
  view?: (typeof views)[number];
  sort?: (typeof sorts)[number];
  project?: string;
  /** A type of `project`. */
  type?: string;
  team?: string;
  priority?: Priority;
  q?: string;
}

const OPEN: StatusCategory[] = ["new", "open", "waiting"];
const viewFilters: Record<
  (typeof views)[number],
  { status?: StatusCategory[]; assignee?: string }
> = {
  mine: { status: OPEN, assignee: "me" },
  unassigned: { status: OPEN, assignee: "none" },
  open: { status: OPEN },
  done: { status: ["resolved", "closed"] },
  all: {},
};

const route = getRouteApi("/signed-in/staff/agent");
const SEARCH_DELAY_MS = 300;

function SearchBox() {
  const { t } = useTranslation();
  const { q = "" } = route.useSearch();
  const navigate = route.useNavigate();
  const input = useRef<HTMLInputElement>(null);
  const timer = useRef<number>(undefined);

  useEffect(() => {
    // Follow the address, for example after going back, but never overwrite what is being typed.
    if (input.current && document.activeElement !== input.current) input.current.value = q;
  }, [q]);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  return (
    <input
      ref={input}
      type="search"
      aria-label={t("inbox.search")}
      placeholder={t("inbox.searchHint")}
      defaultValue={q}
      maxLength={200}
      onChange={(event) => {
        const value = event.target.value.trim();
        window.clearTimeout(timer.current);
        timer.current = window.setTimeout(() => {
          void navigate({
            search: (previous) => ({ ...previous, q: value || undefined }),
            replace: true,
          });
        }, SEARCH_DELAY_MS);
      }}
      className="w-full rounded border border-line-strong bg-surface px-3 py-1.5 text-sm sm:max-w-xs"
    />
  );
}

function Filters() {
  const { t } = useTranslation();
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const projects = useQuery(projectsQuery).data ?? [];
  const teams = useQuery(teamsQuery).data ?? [];
  const config = useQuery({
    ...projectConfigQuery(search.project ?? ""),
    enabled: search.project !== undefined,
  }).data;
  const set = (change: InboxSearch) =>
    void navigate({ search: (previous) => ({ ...previous, ...change }) });

  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-flow-col sm:auto-cols-fr sm:grid-cols-none">
      <SelectField
        label={t("inbox.project")}
        value={search.project ?? ""}
        onChange={(event) => set({ project: event.target.value || undefined, type: undefined })}
      >
        <option value="">{t("inbox.any")}</option>
        {projects.map((project) => (
          <option key={project.key} value={project.key}>
            {project.name}
          </option>
        ))}
      </SelectField>
      {config && (
        <SelectField
          label={t("ticket.type")}
          value={search.type ?? ""}
          onChange={(event) => set({ type: event.target.value || undefined })}
        >
          <option value="">{t("inbox.any")}</option>
          {config.types.map((type) => (
            <option key={type.id} value={type.id}>
              {type.name}
            </option>
          ))}
        </SelectField>
      )}
      <SelectField
        label={t("inbox.priority")}
        value={search.priority ?? ""}
        onChange={(event) => set({ priority: (event.target.value || undefined) as Priority })}
      >
        <option value="">{t("inbox.any")}</option>
        {priorities.map((priority) => (
          <option key={priority} value={priority}>
            {t(`priorities.${priority}`)}
          </option>
        ))}
      </SelectField>
      <SelectField
        label={t("inbox.team")}
        value={search.team ?? ""}
        onChange={(event) => set({ team: event.target.value || undefined })}
      >
        <option value="">{t("inbox.any")}</option>
        {teams.map((team) => (
          <option key={team.id} value={team.id}>
            {team.name}
          </option>
        ))}
      </SelectField>
      <SelectField
        label={t("inbox.sort")}
        value={search.sort ?? "updated"}
        onChange={(event) => set({ sort: event.target.value as InboxSearch["sort"] })}
      >
        {sorts.map((sort) => (
          <option key={sort} value={sort}>
            {t(`inbox.sorts.${sort}`)}
          </option>
        ))}
      </SelectField>
    </div>
  );
}

function TicketTable({ tickets }: { tickets: Schemas["TicketSummary"][] }) {
  const { t } = useTranslation();
  if (tickets.length === 0) return <p className="text-muted">{t("inbox.empty")}</p>;
  const heading = "px-3 py-2 text-left font-medium";
  return (
    <div className="rounded border border-line bg-surface">
      <table className="w-full table-fixed text-sm">
        <thead className="border-b border-line text-xs text-muted">
          <tr>
            <th className={`${heading} hidden w-24 sm:table-cell`}>{t("ticket.key")}</th>
            <th className={heading}>{t("ticket.title")}</th>
            <th className={`${heading} w-28 md:w-32`}>{t("ticket.status")}</th>
            <th className={`${heading} hidden w-24 sm:table-cell`}>{t("ticket.priority")}</th>
            <th className={`${heading} hidden w-32 md:table-cell`}>{t("timer.heading")}</th>
            <th className={`${heading} hidden w-36 md:table-cell`}>{t("ticket.assignee")}</th>
            <th className={`${heading} hidden w-32 lg:table-cell`}>{t("ticket.updated")}</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {tickets.map((ticket) => (
            // The title's link covers the whole row.
            <tr key={ticket.key} className="relative hover:bg-canvas">
              <td className="hidden px-3 py-2.5 text-muted sm:table-cell">{ticket.key}</td>
              <td className="px-3 py-2.5">
                <Link
                  to="/agent/tickets/$key"
                  params={{ key: ticket.key }}
                  className="block truncate font-medium after:absolute after:inset-0"
                >
                  {ticket.title}
                </Link>
                <span className="block truncate text-xs text-muted">
                  <span className="sm:hidden">{ticket.key} · </span>
                  {ticket.requester.name}
                  {ticket.customer_org && ` · ${ticket.customer_org.name}`}
                </span>
              </td>
              <td className="px-3 py-2.5">
                <StatusLabel status={ticket.status} />
              </td>
              <td className="hidden px-3 py-2.5 sm:table-cell">
                <PriorityLabel priority={ticket.priority} />
              </td>
              <td className="hidden px-3 py-2.5 md:table-cell">
                <NextDue timers={ticket.timers} />
              </td>
              <td className="hidden truncate px-3 py-2.5 md:table-cell">
                {ticket.assignee?.name ?? (
                  <span className="text-muted">{t("ticket.unassigned")}</span>
                )}
              </td>
              <td className="hidden px-3 py-2.5 text-muted lg:table-cell">
                <Time value={ticket.updated_at} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function InboxPage() {
  const { t } = useTranslation();
  const { view = "open", priority, ...search } = route.useSearch();
  const filters = { ...search, priority: priority && [priority], ...viewFilters[view] };
  const tickets = useInfiniteQuery({
    queryKey: ["tickets", filters],
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/tickets", {
          params: { query: { ...filters, cursor: pageParam } },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    placeholderData: (previous) => previous,
  });
  // New staff from single sign-on start like this.
  const hasNoProjects = useQuery(projectsQuery).data?.length === 0;

  return (
    <div className="space-y-4">
      <title>{`${t(`inbox.${view}`)} · ${t("app.name")}`}</title>
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="mr-auto text-2xl font-semibold">{t("inbox.title")}</h1>
        <SearchBox />
        <Link to="/agent/new" className={primaryLink}>
          {t("inbox.newTicket")}
        </Link>
      </div>
      <nav
        aria-label={t("inbox.views")}
        className="flex flex-wrap gap-x-5 gap-y-1 border-b border-line"
      >
        {views.map((option) => (
          <Link
            key={option}
            to="/agent"
            search={(previous) => ({ ...previous, view: option })}
            aria-current={option === view ? "page" : undefined}
            className={tabLink(option === view)}
          >
            {t(`inbox.${option}`)}
          </Link>
        ))}
      </nav>
      <Filters />
      <Loaded query={tickets}>
        {(data) => (
          <div className={tickets.isPlaceholderData ? "opacity-60" : ""}>
            {hasNoProjects ? (
              <p>{t("inbox.noProjects")}</p>
            ) : (
              <TicketTable tickets={data.pages.flatMap((page) => page.items)} />
            )}
          </div>
        )}
      </Loaded>
      {tickets.hasNextPage && (
        <Button disabled={tickets.isFetchingNextPage} onClick={() => void tickets.fetchNextPage()}>
          {t("inbox.more")}
        </Button>
      )}
    </div>
  );
}
