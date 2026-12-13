import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api, unwrap } from "../../api";
import { DeleteDialog } from "../../components/lists";
import { Time } from "../../components/Time";
import { Button, ErrorAlert, Loaded, tabLink } from "../../components/ui";
import { ConflictsTab } from "./ConflictsTab";
import { ConnectionDialog } from "./ConnectionDialog";
import { HealthLabel } from "./HealthLabel";
import { LinksTab } from "./LinksTab";
import { LogTab } from "./LogTab";
import { PeopleTab } from "./PeopleTab";
import { ProblemsTab } from "./ProblemsTab";
import { connectionQuery, connectionsQuery, integrationsKey, type Connection } from "./queries";
import { WebhookTab } from "./WebhookTab";

export const connectionTabs = [
  "links",
  "problems",
  "conflicts",
  "people",
  "webhook",
  "log",
] as const;

export interface ConnectionSearch {
  tab?: (typeof connectionTabs)[number];
}

const route = getRouteApi("/signed-in/staff/admin/connections/$id");

/** How it is doing, and what can be done about it. */
function Overview({ connection }: { connection: Connection }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const navigate = useNavigate();
  const [dialog, setDialog] = useState<"edit" | "delete" | null>(null);
  const path = { connection_id: connection.id };
  const refresh = () => client.invalidateQueries({ queryKey: integrationsKey });
  const test = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/integrations/connections/{connection_id}/test", { params: { path } }),
      ),
    onSettled: refresh,
  });
  const pause = useMutation({
    mutationFn: (paused: boolean) =>
      unwrap(
        api.PATCH("/api/v1/integrations/connections/{connection_id}", {
          params: { path },
          body: { paused },
        }),
      ),
    onSettled: refresh,
  });
  const isPaused = connection.health === "paused";

  return (
    <section className="space-y-3" aria-label={t("integrations.state")}>
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="mr-auto min-w-0 text-2xl font-semibold wrap-anywhere">{connection.name}</h1>
        <Button disabled={test.isPending} onClick={() => test.mutate()}>
          {t("integrations.test")}
        </Button>
        <Button disabled={pause.isPending} onClick={() => pause.mutate(!isPaused)}>
          {isPaused ? t("integrations.continue") : t("integrations.pause")}
        </Button>
        <Button onClick={() => setDialog("edit")}>{t("common.edit")}</Button>
        {connection.links.every((link) => link.state === "draft") && (
          <Button onClick={() => setDialog("delete")}>{t("common.delete")}</Button>
        )}
      </div>
      <p className="text-sm text-muted">
        {connection.connector} · <HealthLabel connection={connection} />
        {connection.last_success_at && (
          <>
            {" · "}
            {t("integrations.lastSuccess")} <Time value={connection.last_success_at} />
          </>
        )}
        {connection.waiting > 0 && (
          <> · {t("integrations.counts.waiting", { count: connection.waiting })}</>
        )}
      </p>
      {connection.pause_reason === "authentication" && (
        <p className="text-sm text-danger">{t("integrations.refusedHint")}</p>
      )}
      {connection.blocked_until && connection.health === "limited" && (
        <p className="text-sm text-muted">
          {t("integrations.limitedHint")} <Time value={connection.blocked_until} />
        </p>
      )}
      {connection.last_error && ["degraded", "paused"].includes(connection.health) && (
        <p className="text-sm wrap-anywhere text-danger">
          {t("integrations.lastError", { text: connection.last_error })}
        </p>
      )}
      <ErrorAlert error={test.error ?? pause.error} />
      {test.data && (
        <p
          role="status"
          className={`text-sm wrap-anywhere ${test.data.ok ? "text-ok" : "text-danger"}`}
        >
          {t(test.data.ok ? "integrations.testOk" : "integrations.testFailed", {
            text: test.data.message,
          })}
        </p>
      )}
      {dialog === "edit" && (
        <ConnectionDialog
          connection={connection}
          onSaved={() => {
            test.reset();
            setDialog(null);
          }}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog === "delete" && (
        <DeleteDialog
          name={connection.name}
          refresh={connectionsQuery.queryKey}
          conflict={t("integrations.used")}
          remove={async () => {
            await unwrap(
              api.DELETE("/api/v1/integrations/connections/{connection_id}", { params: { path } }),
            );
            await navigate({ to: "/admin/connections" });
          }}
          onClose={() => setDialog(null)}
        />
      )}
    </section>
  );
}

const tabs = {
  links: LinksTab,
  problems: ProblemsTab,
  conflicts: ConflictsTab,
  people: PeopleTab,
  webhook: WebhookTab,
  log: LogTab,
};

export function ConnectionPage() {
  const { t } = useTranslation();
  const { id } = route.useParams();
  const { tab = "links" } = route.useSearch();
  const connection = useQuery(connectionQuery(id));
  const Tab = tabs[tab];
  return (
    <div className="space-y-5">
      <p className="text-sm text-muted">
        <Link to="/admin/connections" className="text-accent underline">
          {t("integrations.title")}
        </Link>
      </p>
      <Loaded query={connection} messages={{ 404: t("integrations.notFound") }}>
        {(data) => (
          <>
            <title>{`${data.name} · ${t("app.name")}`}</title>
            <Overview connection={data} />
            <nav
              aria-label={t("integrations.sections")}
              className="flex flex-wrap gap-x-4 border-b border-line"
            >
              {connectionTabs
                .filter((name) => name !== "webhook" || data.webhook_url !== null)
                .map((name) => {
                  const count =
                    name === "problems" || name === "conflicts" ? data[name] : undefined;
                  return (
                    <Link
                      key={name}
                      to="/admin/connections/$id"
                      params={{ id }}
                      search={{ tab: name === "links" ? undefined : name }}
                      className={tabLink(name === tab)}
                      aria-current={name === tab ? "page" : undefined}
                    >
                      {t(`integrations.tabs.${name}`)}
                      {count ? ` (${count})` : ""}
                    </Link>
                  );
                })}
            </nav>
            <Tab connection={data} />
          </>
        )}
      </Loaded>
    </div>
  );
}
