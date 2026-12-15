import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { List, ListPage, Row } from "../../components/lists";
import { Loaded } from "../../components/ui";
import { ConnectionDialog } from "./ConnectionDialog";
import { HealthLabel } from "./HealthLabel";
import { connectionsQuery } from "./queries";

export function ConnectionsPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const connections = useQuery(connectionsQuery);
  const [adding, setAdding] = useState(false);
  return (
    <ListPage
      title={t("integrations.title")}
      hint={t("integrations.hint")}
      add={t("integrations.addConnection")}
      onAdd={() => setAdding(true)}
    >
      <Loaded query={connections}>
        {(data) => (
          <List items={data}>
            {(connection) => (
              <Row
                key={connection.id}
                title={
                  <Link
                    to="/admin/connections/$id"
                    params={{ id: connection.id }}
                    className="text-accent underline"
                  >
                    {connection.name}
                  </Link>
                }
                detail={[
                  connection.connector,
                  t("integrations.counts.links", { count: connection.links.length }),
                  connection.problems > 0 &&
                    t("integrations.counts.problems", { count: connection.problems }),
                  connection.conflicts > 0 &&
                    t("integrations.counts.conflicts", { count: connection.conflicts }),
                ]
                  .filter(Boolean)
                  .join(" · ")}
                actions={<HealthLabel connection={connection} />}
              />
            )}
          </List>
        )}
      </Loaded>
      {adding && (
        <ConnectionDialog
          onSaved={(saved) =>
            void navigate({ to: "/admin/connections/$id", params: { id: saved.id } })
          }
          onClose={() => setAdding(false)}
        />
      )}
    </ListPage>
  );
}
