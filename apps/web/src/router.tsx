import type { QueryClient } from "@tanstack/react-query";
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  Link,
  notFound,
  Outlet,
  redirect,
  type ErrorComponentProps,
  type RouterHistory,
} from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { meQuery, type Role } from "./api";
import { AdminArea, AppShell } from "./components/AppShell";
import { Button, ErrorAlert } from "./components/ui";
import {
  CustomersPage,
  PeoplePage,
  ProjectsPage,
  StatusPage,
  TeamsPage,
} from "./features/admin/pages";
import { EmailPage } from "./features/admin/email";
import {
  ProjectSettingsPage,
  settingsTabs,
  type SettingsSearch,
} from "./features/admin/ProjectSettingsPage";
import { CalendarsPage } from "./features/admin/sla";
import { WebhooksPage } from "./features/admin/webhooks";
import {
  ArticlePage,
  ArticlesPage,
  NewArticlePage,
  type ArticlesSearch,
} from "./features/articles/pages";
import {
  AccountPage,
  ForgotPasswordPage,
  LoginPage,
  SetPasswordPage,
  type LoginSearch,
} from "./features/auth/pages";
import { NotificationsPage } from "./features/notifications/NotificationsPage";
import { GuidePage, HelpPage } from "./features/help/pages";
import {
  CatalogPage,
  PortalPage,
  RequestPage,
  RequestsPage,
  requestViews,
  type RequestsSearch,
} from "./features/portal/pages";
import { CatalogItemPage, NewRequestPage } from "./features/portal/RequestForm";
import {
  ConnectionPage,
  connectionTabs,
  type ConnectionSearch,
} from "./features/integrations/ConnectionPage";
import { ConnectionsPage } from "./features/integrations/ConnectionsPage";
import { LinkPage } from "./features/integrations/LinkPage";
import { InboxPage, sorts, views, type InboxSearch } from "./features/tickets/InboxPage";
import { NewTicketPage } from "./features/tickets/NewTicketPage";
import { RepliesPage } from "./features/tickets/RepliesPage";
import { priorities } from "./features/tickets/shared";
import { TicketPage } from "./features/tickets/TicketPage";

/* TanStack Router's redirects are thrown values, not Errors. */
/* eslint-disable @typescript-eslint/only-throw-error */

function NotFoundPage() {
  const { t } = useTranslation();
  return (
    <div className="p-6">
      <h1 className="text-2xl font-semibold">{t("notFound.title")}</h1>
      <Link to="/" className="mt-3 inline-block text-accent underline">
        {t("notFound.home")}
      </Link>
    </div>
  );
}

function ErrorPage({ error }: ErrorComponentProps) {
  const { t } = useTranslation();
  return (
    <div className="space-y-3 p-6">
      <ErrorAlert error={error instanceof Error ? error : new Error(String(error))} />
      <Button onClick={() => window.location.reload()}>{t("common.tryAgain")}</Button>
    </div>
  );
}

/** The option that equals an untrusted value from the address, if there is one. */
function oneOf<T extends string>(options: readonly T[], value: unknown): T | undefined {
  return options.find((option) => option === value);
}

function shortText(value: unknown): string | undefined {
  // The router reads "?q=123" as a number.
  const text = typeof value === "number" ? String(value) : value;
  return typeof text === "string" && text !== "" ? text.slice(0, 200) : undefined;
}

const root = createRootRouteWithContext<{ queryClient: QueryClient }>()({
  component: Outlet,
  notFoundComponent: NotFoundPage,
  errorComponent: ErrorPage,
});

const login = createRoute({
  getParentRoute: () => root,
  path: "/login",
  component: LoginPage,
  validateSearch: (search: Record<string, unknown>): LoginSearch => ({
    // Only paths on this site. "//host" and "/\host" would lead to another one.
    return_to:
      typeof search.return_to === "string" && /^\/(?![/\\])/.test(search.return_to)
        ? search.return_to
        : undefined,
    error: oneOf(["oidc_failed", "oidc_no_account"], search.error),
    password_set: search.password_set === true || undefined,
  }),
});

const setPassword = createRoute({
  getParentRoute: () => root,
  path: "/set-password",
  component: SetPasswordPage,
});

const forgotPassword = createRoute({
  getParentRoute: () => root,
  path: "/forgot-password",
  component: ForgotPasswordPage,
});

const signedIn = createRoute({
  getParentRoute: () => root,
  id: "signed-in",
  component: AppShell,
  beforeLoad: async ({ context, location }) => {
    const me = await context.queryClient.ensureQueryData(meQuery);
    if (!me) throw redirect({ to: "/login", search: { return_to: location.href } });
    return { me };
  },
});

const staffRoles: Role[] = ["agent", "manager", "admin"];

const allow = (roles: Role[], role: Role) => {
  if (!roles.includes(role)) throw redirect({ to: "/" });
};

const home = createRoute({
  getParentRoute: () => signedIn,
  path: "/",
  beforeLoad: ({ context }) => {
    throw redirect({ to: context.me.role === "customer" ? "/portal" : "/agent" });
  },
});

const portal = createRoute({
  getParentRoute: () => signedIn,
  path: "/portal",
  component: PortalPage,
  beforeLoad: ({ context }) => allow(["customer"], context.me.role),
});

const requests = createRoute({
  getParentRoute: () => signedIn,
  path: "/portal/requests",
  component: RequestsPage,
  validateSearch: (search: Record<string, unknown>): RequestsSearch => ({
    view: oneOf(requestViews, search.view),
  }),
  beforeLoad: ({ context }) => allow(["customer"], context.me.role),
});

const request = createRoute({
  getParentRoute: () => signedIn,
  path: "/portal/requests/$key",
  component: RequestPage,
  beforeLoad: ({ context }) => allow(["customer"], context.me.role),
});

const newRequest = createRoute({
  getParentRoute: () => signedIn,
  path: "/portal/new",
  component: NewRequestPage,
  beforeLoad: ({ context }) => allow(["customer"], context.me.role),
});

const catalog = createRoute({
  getParentRoute: () => signedIn,
  path: "/catalog",
  component: CatalogPage,
});

const catalogItem = createRoute({
  getParentRoute: () => signedIn,
  path: "/catalog/$id",
  component: CatalogItemPage,
});

const articles = createRoute({
  getParentRoute: () => signedIn,
  path: "/articles",
  component: ArticlesPage,
  validateSearch: (search: Record<string, unknown>): ArticlesSearch => ({
    q: shortText(search.q),
  }),
});

const newArticle = createRoute({
  getParentRoute: () => signedIn,
  path: "/articles/new",
  component: NewArticlePage,
  beforeLoad: ({ context }) => allow(staffRoles, context.me.role),
});

const article = createRoute({
  getParentRoute: () => signedIn,
  path: "/articles/$id",
  component: ArticlePage,
});

const account = createRoute({
  getParentRoute: () => signedIn,
  path: "/account",
  component: AccountPage,
});

const notifications = createRoute({
  getParentRoute: () => signedIn,
  path: "/notifications",
  component: NotificationsPage,
});

const help = createRoute({
  getParentRoute: () => signedIn,
  path: "/help",
  component: HelpPage,
  loader: () => import("./features/help/guides"),
});

const guide = createRoute({
  getParentRoute: () => signedIn,
  path: "/help/$guide",
  component: GuidePage,
  loader: async ({ params }) => {
    const { guides, resolveLink } = await import("./features/help/guides");
    const guide = guides.find((item) => item.id === params.guide);
    if (!guide) throw notFound();
    return { guides, guide, resolveLink };
  },
});

const staff = createRoute({
  getParentRoute: () => signedIn,
  id: "staff",
  beforeLoad: ({ context }) => allow(staffRoles, context.me.role),
});

const inbox = createRoute({
  getParentRoute: () => staff,
  path: "/agent",
  component: InboxPage,
  validateSearch: (search: Record<string, unknown>): InboxSearch => ({
    view: oneOf(views, search.view),
    sort: oneOf(sorts, search.sort),
    priority: oneOf(priorities, search.priority),
    project: shortText(search.project),
    type: shortText(search.type),
    team: shortText(search.team),
    q: shortText(search.q),
  }),
});

const newTicket = createRoute({
  getParentRoute: () => staff,
  path: "/agent/new",
  component: NewTicketPage,
});

const ticket = createRoute({
  getParentRoute: () => staff,
  path: "/agent/tickets/$key",
  component: TicketPage,
});

const replies = createRoute({
  getParentRoute: () => staff,
  path: "/agent/replies",
  component: RepliesPage,
});

const admin = createRoute({
  getParentRoute: () => staff,
  path: "/admin",
  component: AdminArea,
  beforeLoad: ({ context }) => allow(["manager", "admin"], context.me.role),
});

const adminHome = createRoute({
  getParentRoute: () => admin,
  path: "/",
  beforeLoad: () => {
    throw redirect({ to: "/admin/projects" });
  },
});

const projects = createRoute({
  getParentRoute: () => admin,
  path: "/projects",
  component: ProjectsPage,
});

const projectSettings = createRoute({
  getParentRoute: () => admin,
  path: "/projects/$key",
  component: ProjectSettingsPage,
  validateSearch: (search: Record<string, unknown>): SettingsSearch => ({
    tab: oneOf(settingsTabs, search.tab),
  }),
});

const calendars = createRoute({
  getParentRoute: () => admin,
  path: "/calendars",
  component: CalendarsPage,
});

const teams = createRoute({ getParentRoute: () => admin, path: "/teams", component: TeamsPage });

const customers = createRoute({
  getParentRoute: () => admin,
  path: "/customers",
  component: CustomersPage,
});

const people = createRoute({
  getParentRoute: () => admin,
  path: "/people",
  component: PeoplePage,
  beforeLoad: ({ context }) => allow(["admin"], context.me.role),
});

const email = createRoute({
  getParentRoute: () => admin,
  path: "/email",
  component: EmailPage,
  beforeLoad: ({ context }) => allow(["admin"], context.me.role),
});

const webhooks = createRoute({
  getParentRoute: () => admin,
  path: "/webhooks",
  component: WebhooksPage,
  beforeLoad: ({ context }) => allow(["admin"], context.me.role),
});

const connections = createRoute({
  getParentRoute: () => admin,
  path: "/connections",
  component: ConnectionsPage,
  beforeLoad: ({ context }) => allow(["admin"], context.me.role),
});

const connection = createRoute({
  getParentRoute: () => admin,
  path: "/connections/$id",
  component: ConnectionPage,
  validateSearch: (search: Record<string, unknown>): ConnectionSearch => ({
    tab: oneOf(connectionTabs, search.tab),
  }),
  beforeLoad: ({ context }) => allow(["admin"], context.me.role),
});

const projectLink = createRoute({
  getParentRoute: () => admin,
  path: "/connections/$id/links/$linkId",
  component: LinkPage,
  beforeLoad: ({ context }) => allow(["admin"], context.me.role),
});

const status = createRoute({
  getParentRoute: () => admin,
  path: "/status",
  component: StatusPage,
  beforeLoad: ({ context }) => allow(["admin"], context.me.role),
});

const routeTree = root.addChildren([
  login,
  setPassword,
  forgotPassword,
  signedIn.addChildren([
    home,
    portal,
    requests,
    request,
    newRequest,
    catalog,
    catalogItem,
    articles,
    newArticle,
    article,
    account,
    notifications,
    help,
    guide,
    staff.addChildren([
      inbox,
      newTicket,
      ticket,
      replies,
      admin.addChildren([
        adminHome,
        projects,
        projectSettings,
        calendars,
        teams,
        customers,
        people,
        email,
        webhooks,
        connections,
        connection,
        projectLink,
        status,
      ]),
    ]),
  ]),
]);

export function makeRouter(queryClient: QueryClient, history?: RouterHistory) {
  return createRouter({ routeTree, history, context: { queryClient } });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof makeRouter>;
  }
}
