import { useMutation, useQuery, useQueryClient, type QueryKey } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import {
  activeStaffQuery,
  api,
  customerOrgsQuery,
  projectsQuery,
  teamsQuery,
  unwrap,
  usersQuery,
  type Role,
  type Schemas,
  type User,
} from "../../api";
import {
  Button,
  CheckboxField,
  Dialog,
  ErrorAlert,
  FormActions,
  Loaded,
  text,
  TextAreaField,
  TextField,
} from "../../components/ui";
import { UserDialog } from "./UserDialog";

type Team = Schemas["TeamOut"];
type Org = Schemas["Ref"];
type Project = Schemas["ProjectOut"];

/** A page with a heading, a button that adds something, and a list. */
function ListPage({
  title,
  hint,
  add,
  onAdd,
  children,
}: {
  title: string;
  hint?: string;
  add: string;
  onAdd: () => void;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <div className="space-y-4">
      <title>{`${title} · ${t("app.name")}`}</title>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">{title}</h1>
        <Button variant="primary" onClick={onAdd}>
          {add}
        </Button>
      </div>
      {hint && <p className="text-sm text-muted">{hint}</p>}
      {children}
    </div>
  );
}

function List<T>({ items, children }: { items: T[]; children: (item: T) => ReactNode }) {
  const { t } = useTranslation();
  if (items.length === 0) return <p className="text-muted">{t("admin.empty")}</p>;
  return (
    <ul className="divide-y divide-line rounded border border-line bg-surface">
      {items.map(children)}
    </ul>
  );
}

function Row({
  title,
  detail,
  actions,
}: {
  title: ReactNode;
  detail?: ReactNode;
  actions: ReactNode;
}) {
  return (
    <li className="flex flex-wrap items-center gap-3 px-4 py-3">
      <div className="mr-auto min-w-0 wrap-anywhere">
        <p className="text-sm font-medium">{title}</p>
        {detail && <p className="text-xs text-muted">{detail}</p>}
      </div>
      {actions}
    </li>
  );
}

/** A dialog with a form that saves one thing and then refreshes a list. */
function FormDialog({
  title,
  refresh,
  conflict,
  save,
  onClose,
  children,
}: {
  title: string;
  refresh: QueryKey;
  /** Explains that the name or key is taken. */
  conflict: string;
  save: (form: FormData) => Promise<unknown>;
  onClose: () => void;
  children: ReactNode;
}) {
  const client = useQueryClient();
  const mutation = useMutation({
    mutationFn: save,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: refresh });
      onClose();
    },
  });
  return (
    <Dialog title={title} onClose={onClose}>
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          mutation.mutate(new FormData(event.currentTarget));
        }}
      >
        <ErrorAlert error={mutation.error} messages={{ 409: conflict }} />
        {children}
        <FormActions pending={mutation.isPending} onCancel={onClose} />
      </form>
    </Dialog>
  );
}

// People

const allRoles: Role[] = ["customer", "agent", "manager", "admin"];
const USER_LIMIT = 100;

function PasswordLinkDialog({ user, onClose }: { user: User; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const [copied, setCopied] = useState(false);
  const create = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/users/{user_id}/password-link", {
          params: { path: { user_id: user.id } },
        }),
      ),
  });
  return (
    <Dialog title={t("admin.passwordLink")} onClose={onClose}>
      <div className="space-y-4">
        <ErrorAlert error={create.error} />
        {create.data ? (
          <>
            <p className="text-sm">
              {t("admin.passwordLinkHint", {
                name: user.name,
                time: new Date(create.data.expires_at).toLocaleString(i18n.language),
              })}
            </p>
            <TextField
              label={t("admin.link")}
              value={create.data.url}
              readOnly
              onFocus={(event) => event.target.select()}
            />
            {/* Browsers only allow copying on secure pages. Elsewhere, select the text. */}
            {window.isSecureContext && (
              <Button
                onClick={() =>
                  void navigator.clipboard.writeText(create.data.url).then(() => setCopied(true))
                }
              >
                {copied ? t("admin.copied") : t("admin.copy")}
              </Button>
            )}
          </>
        ) : (
          <Button variant="primary" disabled={create.isPending} onClick={() => create.mutate()}>
            {t("admin.passwordLink")}
          </Button>
        )}
        <div className="flex justify-end">
          <Button onClick={onClose}>{t("common.close")}</Button>
        </div>
      </div>
    </Dialog>
  );
}

export function PeoplePage() {
  const { t } = useTranslation();
  const [q, setQ] = useState("");
  const [editing, setEditing] = useState<User | "new" | null>(null);
  const [linking, setLinking] = useState<User | null>(null);
  const users = useQuery(usersQuery(q.trim(), USER_LIMIT));
  return (
    <ListPage title={t("admin.people")} add={t("admin.addUser")} onAdd={() => setEditing("new")}>
      <div className="max-w-xs">
        <TextField
          label={t("admin.searchUsers")}
          type="search"
          value={q}
          maxLength={200}
          onChange={(event) => setQ(event.target.value)}
        />
      </div>
      <Loaded query={users}>
        {(data) => (
          <>
            <List items={data}>
              {(user) => (
                <Row
                  key={user.id}
                  title={user.name}
                  detail={[
                    user.email,
                    t(`roles.${user.role}`),
                    user.customer_org?.name,
                    !user.is_active && t("admin.deactivated"),
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                  actions={
                    <>
                      {user.is_active && (
                        <Button
                          aria-label={`${t("admin.passwordLink")}: ${user.name}`}
                          onClick={() => setLinking(user)}
                        >
                          {t("admin.passwordLink")}
                        </Button>
                      )}
                      <Button
                        aria-label={t("admin.editUser", { name: user.name })}
                        onClick={() => setEditing(user)}
                      >
                        {t("common.edit")}
                      </Button>
                    </>
                  }
                />
              )}
            </List>
            {data.length === USER_LIMIT && (
              <p className="text-sm text-muted">{t("admin.userLimit", { count: USER_LIMIT })}</p>
            )}
          </>
        )}
      </Loaded>
      {editing && (
        <UserDialog
          user={editing === "new" ? undefined : editing}
          roles={allRoles}
          onClose={() => setEditing(null)}
        />
      )}
      {linking && <PasswordLinkDialog user={linking} onClose={() => setLinking(null)} />}
    </ListPage>
  );
}

// Teams

function TeamDialog({ team, onClose }: { team?: Team; onClose: () => void }) {
  const { t } = useTranslation();
  const staff = useQuery(activeStaffQuery);
  const memberIds = new Set(team?.members.map((member) => member.id));
  // Members who have been deactivated are kept unless someone removes them.
  const choices: Org[] = [
    ...(staff.data ?? []),
    ...(team?.members.filter((member) => !staff.data?.some((user) => user.id === member.id)) ?? []),
  ];
  return (
    <FormDialog
      title={team ? t("admin.editTeam", { name: team.name }) : t("admin.addTeam")}
      refresh={teamsQuery.queryKey}
      conflict={t("errors.nameTaken")}
      onClose={onClose}
      save={async (form) => {
        const name = text(form, "name");
        if (!team) return unwrap(api.POST("/api/v1/teams", { body: { name } }));
        return unwrap(
          api.PATCH("/api/v1/teams/{team_id}", {
            params: { path: { team_id: team.id } },
            body: { name, member_ids: form.getAll("member") as string[] },
          }),
        );
      }}
    >
      <TextField
        label={t("common.name")}
        name="name"
        defaultValue={team?.name}
        maxLength={200}
        required
      />
      {team && (
        <fieldset>
          <legend className="mb-1 text-sm font-medium">{t("admin.members")}</legend>
          <div className="max-h-60 space-y-1.5 overflow-y-auto p-1">
            {choices.map((user) => (
              <CheckboxField
                key={user.id}
                label={user.name}
                name="member"
                value={user.id}
                defaultChecked={memberIds.has(user.id)}
              />
            ))}
          </div>
        </fieldset>
      )}
    </FormDialog>
  );
}

export function TeamsPage() {
  const { t } = useTranslation();
  const [editing, setEditing] = useState<Team | "new" | null>(null);
  return (
    <ListPage title={t("admin.teams")} add={t("admin.addTeam")} onAdd={() => setEditing("new")}>
      <Loaded query={useQuery(teamsQuery)}>
        {(teams) => (
          <List items={teams}>
            {(team) => (
              <Row
                key={team.id}
                title={team.name}
                detail={
                  team.members.map((member) => member.name).join(", ") || t("admin.noMembers")
                }
                actions={
                  <Button
                    aria-label={t("admin.editTeam", { name: team.name })}
                    onClick={() => setEditing(team)}
                  >
                    {t("common.edit")}
                  </Button>
                }
              />
            )}
          </List>
        )}
      </Loaded>
      {editing && (
        <TeamDialog
          team={editing === "new" ? undefined : editing}
          onClose={() => setEditing(null)}
        />
      )}
    </ListPage>
  );
}

// Customer organisations

function CustomerDialog({ org, onClose }: { org?: Org; onClose: () => void }) {
  const { t } = useTranslation();
  return (
    <FormDialog
      title={org ? t("admin.editCustomer", { name: org.name }) : t("admin.addCustomer")}
      refresh={customerOrgsQuery.queryKey}
      conflict={t("errors.nameTaken")}
      onClose={onClose}
      save={async (form) => {
        const body = { name: text(form, "name") };
        if (!org) return unwrap(api.POST("/api/v1/customer-orgs", { body }));
        return unwrap(
          api.PATCH("/api/v1/customer-orgs/{org_id}", {
            params: { path: { org_id: org.id } },
            body,
          }),
        );
      }}
    >
      <TextField
        label={t("common.name")}
        name="name"
        defaultValue={org?.name}
        maxLength={200}
        required
      />
    </FormDialog>
  );
}

export function CustomersPage() {
  const { t } = useTranslation();
  const [editing, setEditing] = useState<Org | "new" | null>(null);
  return (
    <ListPage
      title={t("admin.customers")}
      hint={t("admin.customersHint")}
      add={t("admin.addCustomer")}
      onAdd={() => setEditing("new")}
    >
      <Loaded query={useQuery(customerOrgsQuery)}>
        {(orgs) => (
          <List items={orgs}>
            {(org) => (
              <Row
                key={org.id}
                title={org.name}
                actions={
                  <Button
                    aria-label={t("admin.editCustomer", { name: org.name })}
                    onClick={() => setEditing(org)}
                  >
                    {t("common.edit")}
                  </Button>
                }
              />
            )}
          </List>
        )}
      </Loaded>
      {editing && (
        <CustomerDialog
          org={editing === "new" ? undefined : editing}
          onClose={() => setEditing(null)}
        />
      )}
    </ListPage>
  );
}

// Projects

function ProjectDialog({ project, onClose }: { project?: Project; onClose: () => void }) {
  const { t } = useTranslation();
  return (
    <FormDialog
      title={project ? t("admin.editProject", { name: project.name }) : t("admin.addProject")}
      refresh={projectsQuery.queryKey}
      conflict={t("errors.keyTaken")}
      onClose={onClose}
      save={async (form) => {
        const body = {
          name: text(form, "name"),
          description: text(form, "description"),
          customer_visible: form.has("customer_visible"),
        };
        if (!project) {
          return unwrap(
            api.POST("/api/v1/projects", { body: { ...body, key: text(form, "key") } }),
          );
        }
        return unwrap(
          api.PATCH("/api/v1/projects/{key}", {
            params: { path: { key: project.key } },
            body: { ...body, is_archived: form.has("archived") },
          }),
        );
      }}
    >
      <TextField
        label={t("common.name")}
        name="name"
        defaultValue={project?.name}
        maxLength={200}
        required
      />
      {!project && (
        <TextField
          label={t("admin.projectKey")}
          hint={t("admin.projectKeyHint")}
          name="key"
          pattern="[A-Za-z][A-Za-z0-9]{1,9}"
          className="w-32 rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm uppercase"
          required
        />
      )}
      <TextAreaField
        label={t("admin.projectDescription")}
        name="description"
        defaultValue={project?.description}
        rows={2}
      />
      <CheckboxField
        label={t("admin.customerVisible")}
        hint={t("admin.customerVisibleHint")}
        name="customer_visible"
        defaultChecked={project?.customer_visible}
      />
      {project && (
        <CheckboxField
          label={t("admin.archived")}
          hint={t("admin.archivedHint")}
          name="archived"
          defaultChecked={project.is_archived}
        />
      )}
    </FormDialog>
  );
}

export function ProjectsPage() {
  const { t } = useTranslation();
  const [editing, setEditing] = useState<Project | "new" | null>(null);
  return (
    <ListPage
      title={t("admin.projects")}
      add={t("admin.addProject")}
      onAdd={() => setEditing("new")}
    >
      <Loaded query={useQuery(projectsQuery)}>
        {(projects) => (
          <List items={projects}>
            {(project) => (
              <Row
                key={project.key}
                title={`${project.name} (${project.key})`}
                detail={[
                  t(project.customer_visible ? "admin.customerVisible" : "admin.internalOnly"),
                  project.is_archived && t("admin.archived"),
                  project.description,
                ]
                  .filter(Boolean)
                  .join(" · ")}
                actions={
                  <Button
                    aria-label={t("admin.editProject", { name: project.name })}
                    onClick={() => setEditing(project)}
                  >
                    {t("common.edit")}
                  </Button>
                }
              />
            )}
          </List>
        )}
      </Loaded>
      {editing && (
        <ProjectDialog
          project={editing === "new" ? undefined : editing}
          onClose={() => setEditing(null)}
        />
      )}
    </ListPage>
  );
}

// System status

const components = ["database", "storage", "worker"] as const;

export function StatusPage() {
  const { t, i18n } = useTranslation();
  const status = useQuery({
    queryKey: ["system", "status"],
    queryFn: () => unwrap(api.GET("/api/v1/system/status")),
    refetchInterval: 15_000,
  });
  return (
    <div className="space-y-4">
      <title>{`${t("status.title")} · ${t("app.name")}`}</title>
      <h1 className="text-2xl font-semibold">{t("status.title")}</h1>
      {/* Old information would hide an outage, so errors are shown even if there is some. */}
      <Loaded query={{ ...status, data: status.isError ? undefined : status.data }}>
        {(data) => (
          <>
            <dl className="divide-y divide-line rounded border border-line bg-surface">
              {components.map((component) => (
                <div key={component} className="flex justify-between gap-4 px-4 py-3">
                  <dt>{t(`status.components.${component}`)}</dt>
                  <dd className={data[component] === "ok" ? "text-ok" : "text-danger"}>
                    {t(`status.states.${data[component]}`)}
                  </dd>
                </div>
              ))}
            </dl>
            <p className="text-sm text-muted">
              {t("status.version", { version: data.version })}
              {data.worker_last_seen && (
                <>
                  {" · "}
                  {t("status.workerLastSeen", {
                    time: new Date(data.worker_last_seen).toLocaleString(i18n.language),
                  })}
                </>
              )}
            </p>
          </>
        )}
      </Loaded>
    </div>
  );
}
