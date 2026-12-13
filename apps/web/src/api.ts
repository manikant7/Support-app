import { api, type Schemas } from "@support-app/api-client";
import { MutationCache, QueryCache, QueryClient, queryOptions } from "@tanstack/react-query";

export { api, type Schemas };

export type User = Schemas["UserOut"];
export type Role = Schemas["Role"];
export type Ticket = Schemas["TicketOut"];
export type Ref = Schemas["Ref"];
export type Project = Schemas["ProjectOut"];
export type ProjectConfig = Schemas["ProjectConfig"];
export type CustomField = Schemas["CustomFieldOut"];

/** The server answered with an error. Network failures are TypeErrors instead. */
export class ApiError extends Error {
  readonly status: number;
  /** What the server says about it, if it is a sentence. */
  readonly detail: string | null;

  constructor(status: number, detail: string | null = null) {
    super(`The server answered with ${status}`);
    this.status = status;
    this.detail = detail;
  }
}

function readDetail(error: unknown): string | null {
  const detail = typeof error === "object" && error && "detail" in error ? error.detail : null;
  return typeof detail === "string" ? detail : null;
}

/** Turns an API call into a promise of its data that fails on error responses. */
export async function unwrap<T>(
  call: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  const { data, error, response } = await call;
  if (!response.ok) throw new ApiError(response.status, readDetail(error));
  return data as T;
}

/** Who is signed in. Null if nobody is. */
export const meQuery = queryOptions({
  queryKey: ["me"],
  queryFn: async (): Promise<User | null> => {
    try {
      return await unwrap(api.GET("/api/v1/auth/me"));
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) return null;
      throw error;
    }
  },
  staleTime: Infinity,
});

export const projectsQuery = queryOptions({
  queryKey: ["projects"],
  queryFn: () => unwrap(api.GET("/api/v1/projects")),
});

/** Workflow, types, custom fields and staff of a project. Only for staff. */
export const projectConfigQuery = (key: string) =>
  queryOptions({
    queryKey: ["projects", key, "config"],
    queryFn: () => unwrap(api.GET("/api/v1/projects/{key}/config", { params: { path: { key } } })),
  });

/** The custom fields that customers can see and fill in. */
export const customerFieldsQuery = (key: string) =>
  queryOptions({
    queryKey: ["projects", key, "customer-fields"],
    queryFn: () =>
      unwrap(api.GET("/api/v1/projects/{key}/customer-fields", { params: { path: { key } } })),
  });

export const catalogQuery = queryOptions({
  queryKey: ["catalog"],
  queryFn: () => unwrap(api.GET("/api/v1/catalog")),
});

export const articlesQuery = (q: string, limit: number) =>
  queryOptions({
    queryKey: ["articles", "search", q, limit],
    queryFn: () => unwrap(api.GET("/api/v1/articles", { params: { query: { q, limit } } })),
    placeholderData: (previous) => previous,
  });

export const articleQuery = (id: string) =>
  queryOptions({
    queryKey: ["articles", id],
    queryFn: () =>
      unwrap(api.GET("/api/v1/articles/{article_id}", { params: { path: { article_id: id } } })),
  });

export const calendarsQuery = queryOptions({
  queryKey: ["calendars"],
  queryFn: () => unwrap(api.GET("/api/v1/calendars")),
});

export const ticketQuery = (key: string) =>
  queryOptions({
    queryKey: ["ticket", key, "detail"],
    queryFn: () => unwrap(api.GET("/api/v1/tickets/{key}", { params: { path: { key } } })),
  });

export const teamsQuery = queryOptions({
  queryKey: ["teams"],
  queryFn: () => unwrap(api.GET("/api/v1/teams")),
});

export const customerOrgsQuery = queryOptions({
  queryKey: ["customer-orgs"],
  queryFn: () => unwrap(api.GET("/api/v1/customer-orgs")),
});

/** Everyone a ticket can be assigned to. */
export const activeStaffQuery = queryOptions({
  queryKey: ["users", "active-staff"],
  queryFn: () =>
    unwrap(
      api.GET("/api/v1/users", { params: { query: { staff: true, active: true, limit: 500 } } }),
    ),
});

export const usersQuery = (q: string, limit: number) =>
  queryOptions({
    queryKey: ["users", "search", q, limit],
    queryFn: () => unwrap(api.GET("/api/v1/users", { params: { query: { q, limit } } })),
    placeholderData: (previous) => previous,
  });

/** Whether password links can be sent by email. */
export const passwordEmailQuery = queryOptions({
  queryKey: ["email", "password-links"],
  queryFn: () => unwrap(api.GET("/api/v1/auth/forgot-password")),
});

const isClientError = (error: Error) => error instanceof ApiError && error.status < 500;

/** `onSignedOut` runs when a session turns out to have ended. */
export function makeQueryClient(onSignedOut: () => void): QueryClient {
  const onError = (error: Error) => {
    if (!(error instanceof ApiError) || error.status !== 401) return;
    // Signing in with a wrong password is also a 401, but then nobody was signed in.
    if (!client.getQueryData(meQuery.queryKey)) return;
    client.clear();
    onSignedOut();
  };
  const client = new QueryClient({
    queryCache: new QueryCache({ onError }),
    mutationCache: new MutationCache({ onError }),
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        retry: (count, error) => count < 2 && !isClientError(error),
      },
    },
  });
  return client;
}
