import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, Outlet, useNavigate } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { api, meQuery, unwrap } from "../api";
import { HelpLink } from "../features/help/HelpLink";
import { NotificationBell } from "../features/notifications/NotificationBell";
import { useLiveUpdates } from "../live";
import { ThemeSelect } from "./ThemeSelect";
import { Button } from "./ui";

const tab = "border-b-2 py-1 text-sm";
const mainLinks = {
  customer: [
    { to: "/portal", label: "nav.home", exact: true },
    { to: "/portal/requests", label: "portal.requests", exact: false },
    { to: "/articles", label: "articles.title", exact: false },
  ],
  staff: [
    { to: "/agent", label: "nav.agent", exact: false },
    { to: "/catalog", label: "catalog.title", exact: false },
    { to: "/articles", label: "articles.title", exact: false },
  ],
} as const;

const activeProps = { className: "border-accent text-accent" };
const inactiveProps = { className: "border-transparent text-muted hover:text-ink" };

/** The header and navigation around every page for signed-in users. */
export function AppShell() {
  const { t } = useTranslation();
  const client = useQueryClient();
  const navigate = useNavigate();
  const me = useQuery(meQuery).data;
  const isStaff = me && me.role !== "customer";
  useLiveUpdates(isStaff === true);
  const signOut = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/auth/logout")),
    onSuccess: async () => {
      client.clear();
      await navigate({ to: "/login" });
    },
  });

  return (
    <>
      <a
        href="#content"
        className="sr-only focus:not-sr-only focus:absolute focus:m-2 focus:bg-surface focus:p-2"
      >
        {t("app.skipToContent")}
      </a>
      <header className="flex flex-wrap items-center gap-x-6 gap-y-2 border-b border-line bg-surface px-4 py-3">
        <Link to="/" className="font-semibold">
          {t("app.name")}
        </Link>
        <nav aria-label={t("nav.label")} className="flex flex-wrap gap-x-4 gap-y-1">
          {mainLinks[isStaff ? "staff" : "customer"].map(({ to, label, exact }) => (
            <Link
              key={to}
              to={to}
              activeOptions={{ exact, includeSearch: false }}
              className={tab}
              activeProps={activeProps}
              inactiveProps={inactiveProps}
            >
              {t(label)}
            </Link>
          ))}
          {(me?.role === "manager" || me?.role === "admin") && (
            <Link
              to="/admin"
              className={tab}
              activeProps={activeProps}
              inactiveProps={inactiveProps}
            >
              {t("nav.admin")}
            </Link>
          )}
        </nav>
        <div className="ml-auto flex flex-wrap items-center gap-4">
          <ThemeSelect />
          <NotificationBell isStaff={isStaff === true} />
          {me && (
            <Link
              to="/account"
              aria-label={t("nav.account", { name: me.name })}
              className="text-sm underline"
            >
              {me.name}
            </Link>
          )}
          <Button disabled={signOut.isPending} onClick={() => signOut.mutate()}>
            {t("account.signOut")}
          </Button>
          <HelpLink />
        </div>
      </header>
      <main id="content" tabIndex={-1} className="mx-auto max-w-6xl px-4 py-6 outline-none">
        <Outlet />
      </main>
    </>
  );
}

const adminLinks = [
  { to: "/admin/projects", label: "admin.projects", adminOnly: false },
  { to: "/admin/calendars", label: "admin.calendars", adminOnly: false },
  { to: "/admin/teams", label: "admin.teams", adminOnly: false },
  { to: "/admin/customers", label: "admin.customers", adminOnly: false },
  { to: "/admin/people", label: "admin.people", adminOnly: true },
  { to: "/admin/email", label: "email.title", adminOnly: true },
  { to: "/admin/webhooks", label: "automation.webhooks.title", adminOnly: true },
  { to: "/admin/connections", label: "integrations.title", adminOnly: true },
  { to: "/admin/status", label: "admin.status", adminOnly: true },
] as const;

export function AdminArea() {
  const { t } = useTranslation();
  const isAdmin = useQuery(meQuery).data?.role === "admin";
  return (
    <div className="grid gap-6 md:grid-cols-[11rem_minmax(0,1fr)]">
      <nav aria-label={t("admin.sections")} className="flex flex-wrap gap-x-4 md:flex-col">
        {adminLinks
          .filter((link) => isAdmin || !link.adminOnly)
          .map(({ to, label }) => (
            <Link
              key={to}
              to={to}
              className="py-1.5 text-sm"
              activeProps={{ className: "font-semibold text-accent" }}
              inactiveProps={{ className: "text-muted hover:text-ink" }}
            >
              {t(label)}
            </Link>
          ))}
      </nav>
      <div className="min-w-0">
        <Outlet />
      </div>
    </div>
  );
}
