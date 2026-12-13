import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type Schemas = components["schemas"];

/** Same-origin client. The web server proxies /api to the backend. */
export const api = createClient<paths>({
  baseUrl: globalThis.location?.origin,
  // Resolve fetch on each call, so tests can replace it.
  fetch: (request) => globalThis.fetch(request),
});
