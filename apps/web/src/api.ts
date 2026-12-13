import { api, type Schemas } from "@support-app/api-client";
import { MutationCache, QueryCache, QueryClient, queryOptions } from "@tanstack/react-query";

export { api, type Schemas };

export type User = Schemas["UserOut"];
export type Role = Schemas["Role"];
export type Ticket = Schemas["TicketOut"];

/** The server answered with an error. Network failures are TypeErrors instead. */
export class ApiError extends Error {
  readonly status: number;

  constructor(status: number) {
    super(`The server answered with ${status}`);
    this.status = status;
  }
}

/** Turns an API call into a promise of its data that fails on error responses. */
export async function unwrap<T>(call: Promise<{ data?: T; response: Response }>): Promise<T> {
  const { data, response } = await call;
  if (!response.ok) throw new ApiError(response.status);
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
