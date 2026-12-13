import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api, projectsQuery, unwrap } from "../../api";
import { List, Row } from "../../components/lists";
import { Alert, Button, Dialog, FormActions, Loaded, SelectField, text } from "../../components/ui";
import { LinkStatus } from "./LinkStatus";
import { integrationsKey, scopesQuery, type Connection } from "./queries";
import { ServerProblem } from "./ServerProblem";

function AddLink({ connection, onClose }: { connection: Connection; onClose: () => void }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const navigate = useNavigate();
  const scopes = useQuery(scopesQuery(connection.id));
  const projects = useQuery(projectsQuery);
  const add = useMutation({
    mutationFn: (form: FormData) => {
      const scope = scopes.data?.items.find((item) => item.id === text(form, "scope"));
      return unwrap(
        api.POST("/api/v1/integrations/connections/{connection_id}/links", {
          params: { path: { connection_id: connection.id } },
          body: {
            remote_scope: scope?.id ?? "",
            remote_name: scope?.name ?? "",
            project: text(form, "project"),
          },
        }),
      );
    },
    onSuccess: async (link) => {
      await client.invalidateQueries({ queryKey: integrationsKey });
      await navigate({
        to: "/admin/connections/$id/links/$linkId",
        params: { id: connection.id, linkId: link.id },
      });
    },
  });
  return (
    <Dialog title={t("integrations.link.add")} onClose={onClose}>
      <Loaded query={scopes}>
        {({ items, problem }) => (
          <form
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              add.mutate(new FormData(event.currentTarget));
            }}
          >
            {problem && <Alert>{t("integrations.unreachable", { text: problem })}</Alert>}
            <SelectField
              label={t("integrations.link.theirs", { name: connection.name })}
              name="scope"
              defaultValue=""
              required
            >
              <option value="" disabled>
                {t("common.choose")}
              </option>
              {items.map((scope) => (
                <option key={scope.id} value={scope.id}>
                  {scope.name}
                </option>
              ))}
            </SelectField>
            <SelectField
              label={t("integrations.link.ours")}
              name="project"
              defaultValue=""
              required
            >
              <option value="" disabled>
                {t("common.choose")}
              </option>
              {(projects.data ?? []).map((project) => (
                <option key={project.key} value={project.key}>
                  {project.name}
                </option>
              ))}
            </SelectField>
            <p className="text-sm text-muted">{t("integrations.link.addHint")}</p>
            <ServerProblem error={add.error} />
            <FormActions
              pending={add.isPending}
              submit={t("integrations.link.continue")}
              onCancel={onClose}
            />
          </form>
        )}
      </Loaded>
    </Dialog>
  );
}

/** Which projects belong together. */
export function LinksTab({ connection }: { connection: Connection }) {
  const { t } = useTranslation();
  const [adding, setAdding] = useState(false);
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-muted">{t("integrations.link.hint")}</p>
        <Button variant="primary" onClick={() => setAdding(true)}>
          {t("integrations.link.add")}
        </Button>
      </div>
      <List items={connection.links}>
        {(link) => (
          <Row
            key={link.id}
            title={
              <Link
                to="/admin/connections/$id/links/$linkId"
                params={{ id: connection.id, linkId: link.id }}
                className="text-accent underline"
              >
                {t("integrations.link.title", {
                  theirs: link.remote_name,
                  ours: link.project.name,
                })}
              </Link>
            }
            detail={t(`integrations.directions.${link.direction}`)}
            actions={
              <span className="text-sm text-muted">
                <LinkStatus link={link} />
              </span>
            }
          />
        )}
      </List>
      {adding && <AddLink connection={connection} onClose={() => setAdding(false)} />}
    </div>
  );
}
