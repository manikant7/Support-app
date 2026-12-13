import { queryOptions, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { api, unwrap, type Schemas } from "../../api";
import { Time } from "../../components/Time";
import { Button, ErrorAlert, Loaded } from "../../components/ui";
import { integrationsKey, type Connection } from "./queries";
import { RemoteTicketLink } from "./RemoteTicketLink";

type Issue = Schemas["IssueOut"];

const issuesQuery = (connectionId: string) =>
  queryOptions({
    queryKey: [...integrationsKey, "issues", connectionId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/integrations/issues", {
          params: { query: { connection_id: connectionId } },
        }),
      ),
  });

function IssueRow({ issue }: { issue: Issue }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const params = { path: { external_link_id: issue.id } };
  const act = useMutation({
    mutationFn: (action: "retry" | "detach") =>
      unwrap(
        action === "retry"
          ? api.POST("/api/v1/integrations/tickets/{external_link_id}/retry", { params })
          : api.POST("/api/v1/integrations/tickets/{external_link_id}/detach", { params }),
      ),
    onSettled: () => client.invalidateQueries({ queryKey: integrationsKey }),
  });
  const name = issue.ticket_key ?? issue.remote_key ?? "";
  return (
    <li className="space-y-2 px-4 py-3 text-sm">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <p className="mr-auto min-w-0 wrap-anywhere">
          {issue.ticket_key && (
            <Link
              to="/agent/tickets/$key"
              params={{ key: issue.ticket_key }}
              className="text-accent underline"
            >
              {issue.ticket_key}
            </Link>
          )}
          {issue.ticket_key && issue.remote_key && " · "}
          {issue.remote_key && <RemoteTicketLink name={issue.remote_key} url={issue.remote_url} />}
        </p>
        {issue.review !== "duplicate" && (
          <Button
            aria-label={t("integrations.problems.retryName", { name })}
            disabled={act.isPending}
            onClick={() => act.mutate("retry")}
          >
            {t("common.tryAgain")}
          </Button>
        )}
        {issue.ticket_key && (
          <Button
            aria-label={t("integrations.problems.detachName", { name })}
            disabled={act.isPending}
            onClick={() => act.mutate("detach")}
          >
            {t("integrations.problems.detach")}
          </Button>
        )}
      </div>
      <ul className="list-disc pl-5 wrap-anywhere text-danger">
        {issue.review && <li>{t(`integrations.review.${issue.review}`)}</li>}
        {issue.problems.map((problem) => (
          <li key={problem}>{problem}</li>
        ))}
      </ul>
      {issue.retry_at && (
        <p className="text-xs text-muted">
          {t("integrations.problems.next")} <Time value={issue.retry_at} />
        </p>
      )}
      <ErrorAlert error={act.error} />
    </li>
  );
}

/** Tickets that could not be synchronised completely. */
export function ProblemsTab({ connection }: { connection: Connection }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const issues = useQuery(issuesQuery(connection.id));
  const retryAll = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/integrations/connections/{connection_id}/retry", {
          params: { path: { connection_id: connection.id } },
        }),
      ),
    onSettled: () => client.invalidateQueries({ queryKey: integrationsKey }),
  });
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-muted">{t("integrations.problems.hint")}</p>
        <Button disabled={retryAll.isPending} onClick={() => retryAll.mutate()}>
          {t("integrations.problems.retryAll")}
        </Button>
      </div>
      <ErrorAlert error={retryAll.error} />
      {retryAll.isSuccess && (
        <p role="status" className="text-sm text-ok">
          {t("integrations.problems.retrying")}
        </p>
      )}
      <Loaded query={issues}>
        {({ items, total }) =>
          items.length === 0 ? (
            <p className="text-muted">{t("integrations.problems.none")}</p>
          ) : (
            <>
              <ul className="divide-y divide-line rounded border border-line bg-surface">
                {items.map((issue) => (
                  <IssueRow key={issue.id} issue={issue} />
                ))}
              </ul>
              {total > items.length && (
                <p className="text-sm text-muted">
                  {t("integrations.problems.more", { count: total - items.length })}
                </p>
              )}
            </>
          )
        }
      </Loaded>
    </div>
  );
}
