import { queryOptions } from "@tanstack/react-query";
import { api, unwrap, type Schemas } from "../../api";

export type Connection = Schemas["ConnectionOut"];
export type Connector = Schemas["ConnectorOut"];
export type ProjectLink = Schemas["ProjectLinkOut"];
export type Mapping = Schemas["MappingIn"];
export type MappingInfo = Schemas["MappingOut"];
export type LocalField = Schemas["LocalFieldOut"];
export type RemoteField = Schemas["RemoteFieldOut"];
export type Direction = Schemas["Direction"];
export type ConflictRule = Schemas["ConflictRule"];
export type ImportMode = Schemas["ImportMode"];
export type Conflict = Schemas["ConflictOut"];

export const directions: Direction[] = ["in", "out", "both"];
export const conflictRules: ConflictRule[] = ["newest", "local", "remote", "ask"];
export const importModes: ImportMode[] = ["new", "unfinished", "all"];

/** Everything about connections begins with this key. */
export const integrationsKey = ["integrations"];
const REFRESH_MS = 15_000;

export const connectorsQuery = queryOptions({
  queryKey: [...integrationsKey, "connectors"],
  queryFn: () => unwrap(api.GET("/api/v1/integrations/connectors")),
});

export const connectionsQuery = queryOptions({
  queryKey: [...integrationsKey, "connections"],
  queryFn: () => unwrap(api.GET("/api/v1/integrations/connections")),
  refetchInterval: REFRESH_MS,
});

export const connectionQuery = (id: string) =>
  queryOptions({
    queryKey: [...integrationsKey, "connections", id],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/integrations/connections/{connection_id}", {
          params: { path: { connection_id: id } },
        }),
      ),
    refetchInterval: REFRESH_MS,
  });

export const scopesQuery = (id: string) =>
  queryOptions({
    queryKey: [...integrationsKey, "scopes", id],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/integrations/connections/{connection_id}/scopes", {
          params: { path: { connection_id: id } },
        }),
      ),
  });

const isBusy = (link: ProjectLink) =>
  link.state === "active" && (!link.progress.is_listed || link.progress.waiting > 0);

export const linkQuery = (id: string) =>
  queryOptions({
    queryKey: [...integrationsKey, "links", id],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/integrations/links/{link_id}", { params: { path: { link_id: id } } }),
      ),
    refetchInterval: (query) => (query.state.data && isBusy(query.state.data) ? 5_000 : REFRESH_MS),
  });

/** Never refetched by itself, because a form is filled from it and the other system is asked. */
export const mappingQuery = (id: string) =>
  queryOptions({
    queryKey: ["link-mapping", id],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/integrations/links/{link_id}/mapping", {
          params: { path: { link_id: id } },
        }),
      ),
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });

export const ticketLinksQuery = (key: string) =>
  queryOptions({
    queryKey: ["ticket", key, "links"],
    queryFn: () => unwrap(api.GET("/api/v1/tickets/{key}/links", { params: { path: { key } } })),
    refetchInterval: (query) => {
      const waiting = (query.state.data ?? []).filter((link) => link.is_waiting && !link.is_paused);
      if (waiting.length === 0) return false;
      // One with a problem is tried again after a while, not at once.
      return waiting.some((link) => link.problems.length === 0) ? 3_000 : 30_000;
    },
  });
