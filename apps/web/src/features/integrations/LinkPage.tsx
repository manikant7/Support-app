import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { api, unwrap } from "../../api";
import { DeleteDialog } from "../../components/lists";
import { Button, ErrorAlert, Loaded } from "../../components/ui";
import { LinkSettings } from "./LinkSettings";
import { LinkStatus } from "./LinkStatus";
import { MappingEditor } from "./MappingEditor";
import { Preview } from "./Preview";
import {
  connectionQuery,
  integrationsKey,
  linkQuery,
  mappingQuery,
  type Connection,
  type ProjectLink,
} from "./queries";
import { StartForm } from "./StartForm";

const route = getRouteApi("/signed-in/staff/admin/connections/$id/links/$linkId");

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="space-y-3 border-t border-line pt-5">
      <h2 className="text-lg font-semibold">{title}</h2>
      {children}
    </section>
  );
}

function LinkHeader({ link }: { link: ProjectLink }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const navigate = useNavigate();
  const [deleting, setDeleting] = useState(false);
  const path = { link_id: link.id };
  const pause = useMutation({
    mutationFn: (paused: boolean) =>
      unwrap(
        api.PATCH("/api/v1/integrations/links/{link_id}", { params: { path }, body: { paused } }),
      ),
    onSettled: () => client.invalidateQueries({ queryKey: integrationsKey }),
  });
  const title = t("integrations.link.title", { theirs: link.remote_name, ours: link.project.name });
  return (
    <div className="space-y-2">
      <title>{`${title} · ${t("app.name")}`}</title>
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="mr-auto min-w-0 text-2xl font-semibold wrap-anywhere">{title}</h1>
        {link.state === "draft" ? (
          <Button onClick={() => setDeleting(true)}>{t("common.delete")}</Button>
        ) : (
          <Button disabled={pause.isPending} onClick={() => pause.mutate(link.state === "active")}>
            {link.state === "active" ? t("integrations.pause") : t("integrations.continue")}
          </Button>
        )}
      </div>
      <p role="status" className="text-sm text-muted">
        <LinkStatus link={link} />
      </p>
      <ErrorAlert error={pause.error} />
      {deleting && (
        <DeleteDialog
          name={title}
          refresh={[...integrationsKey, "connections"]}
          remove={async () => {
            await unwrap(api.DELETE("/api/v1/integrations/links/{link_id}", { params: { path } }));
            await navigate({
              to: "/admin/connections/$id",
              params: { id: link.connection_id },
            });
          }}
          onClose={() => setDeleting(false)}
        />
      )}
    </div>
  );
}

function LinkContent({ link, connection }: { link: ProjectLink; connection: Connection }) {
  const { t } = useTranslation();
  const mapping = useQuery(mappingQuery(link.id));
  const system = connection.name;
  return (
    <div className="space-y-8">
      <LinkHeader link={link} />
      <Section title={t("integrations.link.settings")}>
        <LinkSettings link={link} connection={connection} />
      </Section>
      <Section title={t("integrations.mapping.title")}>
        <Loaded query={mapping}>
          {(info) => <MappingEditor link={link} info={info} system={system} />}
        </Loaded>
      </Section>
      <Section title={t("integrations.preview.title")}>
        <Preview link={link} system={system} />
      </Section>
      {link.state === "draft" && (
        <Section title={t("integrations.start.title")}>
          <StartForm link={link} system={system} />
        </Section>
      )}
    </div>
  );
}

export function LinkPage() {
  const { t } = useTranslation();
  const { id, linkId } = route.useParams();
  const connection = useQuery(connectionQuery(id));
  const link = useQuery(linkQuery(linkId));
  return (
    <div className="space-y-5">
      <p className="text-sm text-muted">
        <Link to="/admin/connections" className="text-accent underline">
          {t("integrations.title")}
        </Link>{" "}
        /{" "}
        <Link to="/admin/connections/$id" params={{ id }} className="text-accent underline">
          {connection.data?.name ?? "…"}
        </Link>
      </p>
      <Loaded query={connection} messages={{ 404: t("integrations.notFound") }}>
        {(connectionData) => (
          <Loaded query={link} messages={{ 404: t("integrations.notFound") }}>
            {(data) => <LinkContent key={data.id} link={data} connection={connectionData} />}
          </Loaded>
        )}
      </Loaded>
    </div>
  );
}
