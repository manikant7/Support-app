import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  api,
  customerOrgsQuery,
  meQuery,
  projectsQuery,
  unwrap,
  type Project,
  type Role,
  type Schemas,
  type User,
} from "../../api";
import {
  CheckboxField,
  Dialog,
  ErrorAlert,
  FormActions,
  SelectField,
  text,
  TextField,
} from "../../components/ui";
import { useOnlyFresh } from "./SettingsForm";

type Access = Schemas["ProjectAccess"];

/** Chooses between all projects and some. Only administrators may use it. */
function ProjectAccessFields({ projects, chosen }: { projects: Project[]; chosen?: Access }) {
  const { t } = useTranslation();
  const [all, setAll] = useState(chosen?.all_projects ?? true);
  return (
    <fieldset className="space-y-2">
      <legend className="mb-1 text-sm font-medium">{t("admin.projects")}</legend>
      {[true, false].map((option) => (
        <label key={String(option)} className="flex items-center gap-2 text-sm">
          <input
            type="radio"
            name="access"
            value={option ? "all" : "some"}
            className="accent-accent"
            checked={all === option}
            onChange={() => setAll(option)}
          />
          {t(option ? "admin.allProjects" : "admin.someProjects")}
        </label>
      ))}
      {!all && (
        <div className="ml-6 max-h-48 space-y-1.5 overflow-y-auto p-1">
          {projects.map((project) => (
            <CheckboxField
              key={project.key}
              label={`${project.name} (${project.key})`}
              name="project"
              value={project.key}
              defaultChecked={chosen?.projects?.includes(project.key)}
            />
          ))}
        </div>
      )}
    </fieldset>
  );
}

/** Adds a person, or edits `user`. */
export function UserDialog({
  user,
  roles,
  onClose,
  onSaved,
}: {
  user?: User;
  roles: Role[];
  onClose: () => void;
  onSaved?: (user: User) => void;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const orgs = useQuery(customerOrgsQuery);
  const me = useQuery(meQuery).data;
  const isMe = me?.id === user?.id;
  const [role, setRole] = useState<Role>(user?.role ?? roles[0] ?? "customer");
  // Administrators themselves always work in all projects.
  const canLimit = me?.role === "admin" && (role === "agent" || role === "manager");
  const projects = useQuery({ ...projectsQuery, enabled: canLimit });
  const access = useOnlyFresh(
    useQuery({
      queryKey: ["users", user?.id, "project-access"],
      queryFn: () =>
        unwrap(
          api.GET("/api/v1/users/{user_id}/project-access", {
            params: { path: { user_id: user?.id ?? "" } },
          }),
        ),
      enabled: canLimit && user !== undefined,
      staleTime: 0,
    }),
  );
  // Saving without knowing the current access would give access to all projects.
  const accessReady = !canLimit || (projects.data !== undefined && (!user || access.data));
  // Someone who was added although the second step failed must not be added again.
  const [added, setAdded] = useState<User | null>(null);

  const savePerson = async (form: FormData) => {
    const body = {
      name: text(form, "name"),
      email: text(form, "email"),
      customer_org_id: (role === "customer" && text(form, "org")) || null,
    };
    const existing = user ?? added;
    if (!existing) return unwrap(api.POST("/api/v1/users", { body: { ...body, role } }));
    // The server refuses changes to your own role and access.
    const restricted = isMe ? {} : { role, is_active: !user || form.has("active") };
    return unwrap(
      api.PATCH("/api/v1/users/{user_id}", {
        params: { path: { user_id: existing.id } },
        body: { ...body, ...restricted },
      }),
    );
  };

  const save = useMutation({
    mutationFn: async (form: FormData) => {
      const saved = await savePerson(form);
      if (!canLimit) return saved;
      if (!user) setAdded(saved);
      const all_projects = text(form, "access") !== "some";
      await unwrap(
        api.PUT("/api/v1/users/{user_id}/project-access", {
          params: { path: { user_id: saved.id } },
          body: { all_projects, projects: form.getAll("project") as string[] },
        }),
      );
      return { ...saved, all_projects };
    },
    onSettled: () => client.invalidateQueries({ queryKey: ["users"] }),
    onSuccess: (saved) => {
      void client.invalidateQueries({ queryKey: ["teams"] });
      // Who can be assigned.
      void client.invalidateQueries({ queryKey: ["projects"] });
      if (isMe) client.setQueryData(meQuery.queryKey, saved);
      onSaved?.(saved);
      onClose();
    },
  });

  return (
    <Dialog
      title={
        user
          ? t("admin.editName", { name: user.name })
          : t(roles.length > 1 ? "admin.addUser" : "ticket.addCustomer")
      }
      onClose={onClose}
    >
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate(new FormData(event.currentTarget));
        }}
      >
        <ErrorAlert error={save.error} messages={{ 409: t("errors.emailTaken") }} />
        <TextField
          label={t("common.name")}
          name="name"
          defaultValue={user?.name}
          maxLength={200}
          required
        />
        <TextField
          label={t("common.email")}
          name="email"
          type="email"
          defaultValue={user?.email}
          maxLength={320}
          required
        />
        {roles.length > 1 && (
          <SelectField
            label={t("admin.role")}
            value={role}
            disabled={isMe}
            onChange={(event) => setRole(event.target.value as Role)}
          >
            {roles.map((option) => (
              <option key={option} value={option}>
                {t(`roles.${option}`)}
              </option>
            ))}
          </SelectField>
        )}
        {role === "customer" && (
          <SelectField
            // The choice can only be shown once the organisations are loaded.
            key={orgs.status}
            label={t("ticket.customerOrg")}
            name="org"
            defaultValue={user?.customer_org?.id}
            disabled={!orgs.data}
          >
            <option value="">{t("common.none")}</option>
            {orgs.data?.map((org) => (
              <option key={org.id} value={org.id}>
                {org.name}
              </option>
            ))}
          </SelectField>
        )}
        <ErrorAlert error={projects.error ?? access.error} />
        {canLimit && accessReady && projects.data && (
          <ProjectAccessFields projects={projects.data} chosen={access.data} />
        )}
        {user && !isMe && (
          <CheckboxField label={t("admin.active")} name="active" defaultChecked={user.is_active} />
        )}
        <FormActions pending={save.isPending || !orgs.data || !accessReady} onCancel={onClose} />
      </form>
    </Dialog>
  );
}
