import type { QueryClient } from "@tanstack/react-query";
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  Link,
  Outlet,
  redirect,
  type ErrorComponentProps,
  type RouterHistory,
} from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { meQuery, type Role } from "./api";
import { AdminArea, AppShell, StaffArea } from "./components/AppShell";
import { Button, ErrorAlert } from "./components/ui";
import {
  CustomersPage,
  PeoplePage,
  ProjectsPage,
  StatusPage,
  TeamsPage,
} from "./features/admin/pages";
import { AccountPage, LoginPage, SetPasswordPage, type LoginSearch } from "./features/auth/pages";
import { InboxPage, sorts, views, type InboxSearch } from "./features/tickets/InboxPage";
import { NewTicketPage } from "./features/tickets/NewTicketPage";
import { priorities } from "./features/tickets/shared";
import { TicketPage } from "./features/tickets/TicketPage";

/* TanStack Router's redirects are thrown values, not Errors. */
/* eslint-disable @typescript-eslint/only-throw-error */

function PortalPage() {
  const { t } = useTranslation();
  return (
    <>
      <h1 className="text-2xl font-semibold">{t("portal.title")}</h1>
      <p className="mt-3 text-muted">{t("portal.empty")}</p>
    </>
  );
}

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

const account = createRoute({
  getParentRoute: () => signedIn,
  path: "/account",
  component: AccountPage,
});

const staff = createRoute({
  getParentRoute: () => signedIn,
  id: "staff",
  component: StaffArea,
  beforeLoad: ({ context }) => allow(["agent", "manager", "admin"], context.me.role),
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

const status = createRoute({
  getParentRoute: () => admin,
  path: "/status",
  component: StatusPage,
  beforeLoad: ({ context }) => allow(["admin"], context.me.role),
});

const routeTree = root.addChildren([
  login,
  setPassword,
  signedIn.addChildren([
    home,
    portal,
    account,
    staff.addChildren([
      inbox,
      newTicket,
      ticket,
      admin.addChildren([adminHome, projects, teams, customers, people, status]),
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
