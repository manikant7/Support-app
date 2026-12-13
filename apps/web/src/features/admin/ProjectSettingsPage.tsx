import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  api,
  catalogQuery,
  projectConfigQuery,
  projectsQuery,
  teamsQuery,
  unwrap,
  type ProjectConfig,
  type Schemas,
} from "../../api";
import { DeleteDialog, FormDialog, List, Row } from "../../components/lists";
import {
  Button,
  CheckboxField,
  Loaded,
  SelectField,
  tabLink,
  text,
  TextAreaField,
  TextField,
} from "../../components/ui";
import { priorities, type Priority } from "../tickets/shared";
import { AutomationTab } from "./automation";
import { useEditSession, useOnlyFresh } from "./SettingsForm";
import { SlaTab } from "./sla";
import { FieldsTab, TypesTab, WorkflowTab } from "./workflow";

export const settingsTabs = [
  "workflow",
  "types",
  "fields",
  "sla",
  "catalog",
  "automation",
] as const;

export interface SettingsSearch {
  tab?: (typeof settingsTabs)[number];
}

type Item = Schemas["CatalogItemAdmin"];

const itemsKey = (projectKey: string) => ["projects", projectKey, "catalog"];

function ItemDialog({
  projectKey,
  config,
  item,
  onClose,
}: {
  projectKey: string;
  config: ProjectConfig;
  item?: Item;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const teams = useQuery(teamsQuery);
  return (
    <FormDialog
      title={item ? t("admin.editName", { name: item.name }) : t("settings.addItem")}
      refresh={itemsKey(projectKey)}
      disabled={!teams.data}
      onClose={onClose}
      save={async (form) => {
        const body = {
          name: text(form, "name"),
          category: text(form, "category"),
          summary: text(form, "summary"),
          instructions: text(form, "instructions"),
          field_ids: form.getAll("field") as string[],
          type_id: text(form, "type"),
          priority: text(form, "priority") as Priority,
          team_id: text(form, "team") || null,
          is_active: form.has("active"),
        };
        await (item
          ? unwrap(
              api.PUT("/api/v1/catalog/{item_id}", {
                params: { path: { item_id: item.id } },
                body,
              }),
            )
          : unwrap(
              api.POST("/api/v1/projects/{key}/catalog", {
                params: { path: { key: projectKey } },
                body,
              }),
            ));
        void client.invalidateQueries(catalogQuery);
      }}
    >
      <TextField
        label={t("common.name")}
        name="name"
        defaultValue={item?.name}
        maxLength={200}
        required
      />
      <TextField
        label={`${t("settings.category")} (${t("common.optional")})`}
        hint={t("settings.categoryHint")}
        name="category"
        defaultValue={item?.category}
        maxLength={200}
      />
      <TextField
        label={`${t("settings.summary")} (${t("common.optional")})`}
        name="summary"
        defaultValue={item?.summary}
        maxLength={200}
      />
      <TextAreaField
        label={`${t("settings.instructions")} (${t("common.optional")})`}
        hint={t("settings.instructionsHint")}
        name="instructions"
        defaultValue={item?.instructions}
        maxLength={50_000}
        rows={4}
      />
      {config.fields.length > 0 && (
        <fieldset>
          <legend className="mb-1 text-sm font-medium">{t("settings.askFor")}</legend>
          <div className="space-y-1.5">
            {config.fields.map((field) => (
              <CheckboxField
                key={field.id}
                label={field.name}
                name="field"
                value={field.id}
                defaultChecked={item?.field_ids?.includes(field.id)}
              />
            ))}
          </div>
        </fieldset>
      )}
      <fieldset className="space-y-4">
        <legend className="mb-2 text-sm font-medium">{t("settings.newTicketsGet")}</legend>
        <SelectField label={t("ticket.type")} name="type" defaultValue={item?.type_id}>
          {config.types.map((type) => (
            <option key={type.id} value={type.id}>
              {type.name}
            </option>
          ))}
        </SelectField>
        <SelectField
          label={t("ticket.priority")}
          name="priority"
          defaultValue={item?.priority ?? "normal"}
        >
          {priorities.map((priority) => (
            <option key={priority} value={priority}>
              {t(`priorities.${priority}`)}
            </option>
          ))}
        </SelectField>
        <SelectField
          // The choice can only be shown once the teams are loaded.
          key={teams.status}
          label={t("ticket.team")}
          name="team"
          defaultValue={item?.team_id ?? ""}
        >
          <option value="">{t("ticket.noTeam")}</option>
          {teams.data?.map((team) => (
            <option key={team.id} value={team.id}>
              {team.name}
            </option>
          ))}
        </SelectField>
      </fieldset>
      <CheckboxField
        label={t("settings.offered")}
        name="active"
        defaultChecked={item?.is_active ?? true}
      />
    </FormDialog>
  );
}

function CatalogTab({ projectKey, config }: { projectKey: string; config: ProjectConfig }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [editing, setEditing] = useState<Item | "new" | null>(null);
  const [deleting, setDeleting] = useState<Item | null>(null);
  const items = useQuery({
    queryKey: itemsKey(projectKey),
    queryFn: () =>
      unwrap(api.GET("/api/v1/projects/{key}/catalog", { params: { path: { key: projectKey } } })),
  });
  return (
    <div className="space-y-4">
      <p className="text-sm text-muted">{t("settings.catalogHint")}</p>
      <Loaded query={items}>
        {(data) => (
          <List items={data}>
            {(item) => (
              <Row
                key={item.id}
                title={item.name}
                detail={[item.category, item.summary, !item.is_active && t("settings.notOffered")]
                  .filter(Boolean)
                  .join(" · ")}
                actions={
                  <>
                    <Button
                      aria-label={t("admin.editName", { name: item.name })}
                      onClick={() => setEditing(item)}
                    >
                      {t("common.edit")}
                    </Button>
                    <Button
                      aria-label={t("common.deleteName", { name: item.name })}
                      onClick={() => setDeleting(item)}
                    >
                      {t("common.delete")}
                    </Button>
                  </>
                }
              />
            )}
          </List>
        )}
      </Loaded>
      <Button variant="primary" onClick={() => setEditing("new")}>
        {t("settings.addItem")}
      </Button>
      {editing && (
        <ItemDialog
          projectKey={projectKey}
          config={config}
          item={editing === "new" ? undefined : editing}
          onClose={() => setEditing(null)}
        />
      )}
      {deleting && (
        <DeleteDialog
          name={deleting.name}
          refresh={itemsKey(projectKey)}
          remove={async () => {
            await unwrap(
              api.DELETE("/api/v1/catalog/{item_id}", {
                params: { path: { item_id: deleting.id } },
              }),
            );
            void client.invalidateQueries(catalogQuery);
          }}
          onClose={() => setDeleting(null)}
        />
      )}
    </div>
  );
}

const route = getRouteApi("/signed-in/staff/admin/projects/$key");

function SettingsTab({ projectKey }: { projectKey: string }) {
  const { t } = useTranslation();
  const { tab = "workflow" } = route.useSearch();
  const session = useEditSession();
  const config = useOnlyFresh(useQuery({ ...projectConfigQuery(projectKey), staleTime: 0 }));
  return (
    <Loaded query={config} messages={{ 404: t("settings.notFound") }}>
      {(data) => {
        const props = { projectKey, config: data, session };
        if (tab === "workflow") return <WorkflowTab key={session.revision} {...props} />;
        if (tab === "types") return <TypesTab key={session.revision} {...props} />;
        if (tab === "fields") return <FieldsTab key={session.revision} {...props} />;
        if (tab === "sla") return <SlaTab projectKey={projectKey} session={session} />;
        if (tab === "automation") return <AutomationTab {...props} />;
        return <CatalogTab projectKey={projectKey} config={data} />;
      }}
    </Loaded>
  );
}

export function ProjectSettingsPage() {
  const { t } = useTranslation();
  const { key } = route.useParams();
  const { tab = "workflow" } = route.useSearch();
  const project = useQuery(projectsQuery).data?.find((candidate) => candidate.key === key);
  const title = project?.name ?? key;
  return (
    <div className="space-y-4">
      <title>{`${title} · ${t("app.name")}`}</title>
      <p className="text-sm text-muted">
        <Link to="/admin/projects" className="text-accent underline">
          {t("admin.projects")}
        </Link>{" "}
        / {key}
      </p>
      <h1 className="text-2xl font-semibold wrap-anywhere">{title}</h1>
      <nav
        aria-label={t("settings.title")}
        className="flex flex-wrap gap-x-5 gap-y-1 border-b border-line"
      >
        {settingsTabs.map((option) => (
          <Link
            key={option}
            to="/admin/projects/$key"
            params={{ key }}
            search={{ tab: option }}
            aria-current={option === tab ? "page" : undefined}
            className={tabLink(option === tab)}
          >
            {t(option === "automation" ? "automation.title" : `settings.tabs.${option}`)}
          </Link>
        ))}
      </nav>
      {/* Every tab starts afresh. */}
      <SettingsTab key={`${key} ${tab}`} projectKey={key} />
    </div>
  );
}
