import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  api,
  projectConfigQuery,
  projectsQuery,
  teamsQuery,
  unwrap,
  usersQuery,
  type Schemas,
  type User,
} from "../../api";
import { CustomFieldInputs, readCustomFields } from "../../components/CustomFields";
import {
  Alert,
  Button,
  ErrorAlert,
  Loaded,
  SelectField,
  text,
  TextAreaField,
  TextField,
} from "../../components/ui";
import { UserDialog } from "../admin/UserDialog";
import { levels, priorities, type Level, type Priority } from "./shared";

const describe = (user: User) => `${user.name} <${user.email}>`;

/** A text field that suggests people. Its value is a person only once it matches one. */
function RequesterField({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string, user: User | undefined) => void;
}) {
  const { t } = useTranslation();
  const listId = useId();
  // For a chosen person, search by the email address, which is inside the brackets.
  const q = /<(.+)>$/.exec(value)?.[1] ?? value;
  const users = useQuery(usersQuery(q, 20)).data ?? [];
  return (
    <>
      <TextField
        label={t("ticket.requester")}
        hint={t("ticket.requesterHint")}
        list={listId}
        autoComplete="off"
        value={value}
        onChange={(event) => {
          const next = event.target.value;
          onChange(
            next,
            users.find((user) => describe(user) === next),
          );
        }}
      />
      <datalist id={listId}>
        {users.map((user) => (
          <option key={user.id} value={describe(user)} />
        ))}
      </datalist>
    </>
  );
}

function NewTicketForm({ projects }: { projects: Schemas["ProjectOut"][] }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const client = useQueryClient();
  const [project, setProject] = useState(projects[0]?.key ?? "");
  const config = useQuery(projectConfigQuery(project));
  const [impact, setImpact] = useState("");
  const [urgency, setUrgency] = useState("");
  const teams = useQuery(teamsQuery).data ?? [];
  const [requester, setRequester] = useState<{ text: string; user?: User }>({ text: "" });
  const [requesterError, setRequesterError] = useState(false);
  const [addingCustomer, setAddingCustomer] = useState(false);

  const create = useMutation({
    mutationFn: (body: Schemas["TicketCreate"]) => unwrap(api.POST("/api/v1/tickets", { body })),
    onSuccess: async (ticket) => {
      client.setQueryData(["ticket", ticket.key, "detail"], ticket);
      void client.invalidateQueries({ queryKey: ["tickets"] });
      await navigate({ to: "/agent/tickets/$key", params: { key: ticket.key } });
    },
  });

  return (
    <>
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          const unknown = requester.text.trim() !== "" && !requester.user;
          setRequesterError(unknown);
          if (unknown || !config.data) return;
          const form = new FormData(event.currentTarget);
          create.mutate({
            project,
            title: text(form, "title"),
            description: text(form, "description"),
            type_id: text(form, "type"),
            impact: (impact || null) as Level | null,
            urgency: (urgency || null) as Level | null,
            // Not part of the form if it follows from the other two.
            priority: (text(form, "priority") || undefined) as Priority | undefined,
            custom_fields: readCustomFields(form, config.data.fields),
            requester_id: requester.user?.id,
            assignee_id: text(form, "assignee") || null,
            team_id: text(form, "team") || null,
          });
        }}
      >
        <ErrorAlert error={create.error ?? config.error} />
        {requesterError && <Alert>{t("ticket.requesterUnknown")}</Alert>}
        <div className="grid gap-4 sm:grid-cols-2">
          <SelectField
            label={t("ticket.project")}
            value={project}
            onChange={(event) => setProject(event.target.value)}
          >
            {projects.map((project) => (
              <option key={project.key} value={project.key}>
                {project.name}
              </option>
            ))}
          </SelectField>
          <SelectField label={t("ticket.type")} name="type">
            {config.data?.types.map((type) => (
              <option key={type.id} value={type.id}>
                {type.name}
              </option>
            ))}
          </SelectField>
        </div>
        <div>
          <RequesterField
            value={requester.text}
            onChange={(next, user) => setRequester({ text: next, user })}
          />
          <button
            type="button"
            className="mt-1 cursor-pointer text-sm text-accent underline"
            onClick={() => setAddingCustomer(true)}
          >
            {t("ticket.addCustomer")}
          </button>
        </div>
        <TextField label={t("ticket.title")} name="title" maxLength={200} required />
        <TextAreaField
          label={t("ticket.description")}
          hint={t("ticket.descriptionHint")}
          name="description"
          maxLength={50_000}
        />
        {config.data && <CustomFieldInputs key={project} fields={config.data.fields} />}
        <div className="grid gap-4 sm:grid-cols-3">
          <SelectField
            label={t("ticket.impact")}
            value={impact}
            onChange={(event) => setImpact(event.target.value)}
          >
            <option value="">{t("common.notSet")}</option>
            {levels.map((level) => (
              <option key={level} value={level}>
                {t(`levels.${level}`)}
              </option>
            ))}
          </SelectField>
          <SelectField
            label={t("ticket.urgency")}
            value={urgency}
            onChange={(event) => setUrgency(event.target.value)}
          >
            <option value="">{t("common.notSet")}</option>
            {levels.map((level) => (
              <option key={level} value={level}>
                {t(`levels.${level}`)}
              </option>
            ))}
          </SelectField>
          <SelectField
            label={t("ticket.priority")}
            hint={impact && urgency ? t("ticket.calculated") : undefined}
            name="priority"
            defaultValue="normal"
            disabled={impact !== "" && urgency !== ""}
          >
            {priorities.map((priority) => (
              <option key={priority} value={priority}>
                {t(`priorities.${priority}`)}
              </option>
            ))}
          </SelectField>
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          <SelectField label={t("ticket.assignee")} name="assignee">
            <option value="">{t("ticket.unassigned")}</option>
            {config.data?.staff.map((user) => (
              <option key={user.id} value={user.id}>
                {user.name}
              </option>
            ))}
          </SelectField>
          <SelectField label={t("ticket.team")} name="team">
            <option value="">{t("ticket.noTeam")}</option>
            {teams.map((team) => (
              <option key={team.id} value={team.id}>
                {team.name}
              </option>
            ))}
          </SelectField>
        </div>
        <Button type="submit" variant="primary" disabled={create.isPending || !config.data}>
          {t("ticket.create")}
        </Button>
      </form>
      {addingCustomer && (
        <UserDialog
          roles={["customer"]}
          onClose={() => setAddingCustomer(false)}
          onSaved={(user) => setRequester({ text: describe(user), user })}
        />
      )}
    </>
  );
}

export function NewTicketPage() {
  const { t } = useTranslation();
  const projects = useQuery(projectsQuery);
  return (
    <div className="max-w-2xl space-y-6">
      <title>{`${t("inbox.newTicket")} · ${t("app.name")}`}</title>
      <h1 className="text-2xl font-semibold">{t("inbox.newTicket")}</h1>
      <Loaded query={projects}>
        {(all) => {
          const open = all.filter((project) => !project.is_archived);
          if (open.length === 0) return <p className="text-muted">{t("ticket.noProjects")}</p>;
          return <NewTicketForm projects={open} />;
        }}
      </Loaded>
    </div>
  );
}
