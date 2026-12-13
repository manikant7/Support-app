import { queryOptions, useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { api, unwrap } from "../../api";
import { Loaded } from "../../components/ui";
import { ConflictChoice } from "./ConflictChoice";
import { integrationsKey, type Connection } from "./queries";

const conflictsQuery = (connectionId: string) =>
  queryOptions({
    queryKey: [...integrationsKey, "conflicts", connectionId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/integrations/conflicts", {
          params: { query: { connection_id: connectionId } },
        }),
      ),
  });

/** Fields that were changed on both sides, where a person has to decide. */
export function ConflictsTab({ connection }: { connection: Connection }) {
  const { t } = useTranslation();
  const conflicts = useQuery(conflictsQuery(connection.id));
  return (
    <div className="space-y-4">
      <p className="text-sm text-muted">{t("integrations.conflict.hint")}</p>
      <Loaded query={conflicts}>
        {(data) =>
          data.length === 0 ? (
            <p className="text-muted">{t("integrations.conflict.none")}</p>
          ) : (
            <ul className="space-y-4">
              {data.map((conflict) => (
                <li key={conflict.id} className="space-y-1">
                  <p className="text-sm">
                    <Link
                      to="/agent/tickets/$key"
                      params={{ key: conflict.ticket_key }}
                      className="text-accent underline"
                    >
                      {conflict.ticket_key}
                    </Link>
                    {conflict.remote_key && ` · ${conflict.remote_key}`}
                  </p>
                  <ConflictChoice
                    ticketKey={conflict.ticket_key}
                    connection={conflict.connection}
                    conflict={conflict}
                  />
                </li>
              ))}
            </ul>
          )
        }
      </Loaded>
    </div>
  );
}
