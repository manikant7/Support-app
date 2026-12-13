import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import {
  activeStaffQuery,
  api,
  meQuery,
  teamsQuery,
  unwrap,
  type Schemas,
  type Ticket,
} from "../../api";
import { Markdown } from "../../components/Markdown";
import { Time } from "../../components/Time";
import {
  Button,
  ErrorAlert,
  FormActions,
  Loaded,
  SelectField,
  text,
  TextAreaField,
  TextField,
} from "../../components/ui";
import { Composer } from "./Composer";
import { priorities, statuses, types } from "./shared";
import { Timeline } from "./Timeline";

const route = getRouteApi("/signed-in/staff/agent/tickets/$key");

type Change = Omit<Schemas["TicketUpdate"], "version">;

function useUpdateTicket(ticket: Ticket) {
  const client = useQueryClient();
  const queryKey = ["ticket", ticket.key];
  return useMutation({
    mutationFn: ({ version = ticket.version, ...change }: Change & { version?: number }) =>
      unwrap(
        api.PATCH("/api/v1/tickets/{key}", {
          params: { path: { key: ticket.key } },
          body: { version, ...change },
        }),
      ),
    onSuccess: (updated) => client.setQueryData([...queryKey, "detail"], updated),
    // Also after a conflict, to show what the other person changed.
    onSettled: () =>
      Promise.all([
        client.invalidateQueries({ queryKey }),
        client.invalidateQueries({ queryKey: ["tickets"] }),
      ]),
  });
}

/** Title and description, with a form to change them. */
function TicketText({ ticket }: { ticket: Ticket }) {
  const { t } = useTranslation();
  // The ticket as it was when editing began, so that changes made since then are noticed.
  const [editing, setEditing] = useState<Ticket | null>(null);
  const update = useUpdateTicket(ticket);

  if (!editing) {
    return (
      <div className="space-y-3">
        <div className="flex items-start gap-3">
          <h1 className="mr-auto min-w-0 text-2xl font-semibold wrap-anywhere">{ticket.title}</h1>
          <Button
            aria-label={t("ticket.edit")}
            onClick={() => {
              update.reset();
              setEditing(ticket);
            }}
          >
            {t("common.edit")}
          </Button>
        </div>
        {ticket.description ? (
          <Markdown>{ticket.description}</Markdown>
        ) : (
          <p className="text-sm text-muted">{t("ticket.noDescription")}</p>
        )}
      </div>
    );
  }
  return (
    <form
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        update.mutate(
          {
            version: editing.version,
            title: text(form, "title"),
            description: text(form, "description"),
          },
          { onSuccess: () => setEditing(null) },
        );
      }}
    >
      <ErrorAlert error={update.error} messages={{ 409: t("ticket.editConflict") }} />
      <TextField
        label={t("ticket.title")}
        name="title"
        defaultValue={editing.title}
        maxLength={200}
        required
        autoFocus
      />
      <TextAreaField
        label={t("ticket.description")}
        hint={t("ticket.descriptionHint")}
        name="description"
        defaultValue={editing.description}
        maxLength={50_000}
        rows={10}
      />
      <FormActions pending={update.isPending} onCancel={() => setEditing(null)} />
    </form>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-muted">{label}</dt>
      <dd className="wrap-anywhere">{children}</dd>
    </div>
  );
}

/** Fields that are saved as soon as they are changed, and facts. */
function TicketDetails({ ticket }: { ticket: Ticket }) {
  const { t } = useTranslation();
  const update = useUpdateTicket(ticket);
  const me = useQuery(meQuery).data;
  const staff = useQuery(activeStaffQuery).data ?? [];
  const teams = useQuery(teamsQuery).data ?? [];
  // Someone who has left can still be the assignee, and must then be an option.
  const assignees =
    ticket.assignee && !staff.some((user) => user.id === ticket.assignee?.id)
      ? [ticket.assignee, ...staff]
      : staff;
  const disabled = update.isPending;

  return (
    <aside aria-label={t("ticket.details")} className="space-y-4">
      <ErrorAlert error={update.error} messages={{ 409: t("ticket.conflict") }} />
      <SelectField
        label={t("ticket.status")}
        value={ticket.status}
        disabled={disabled}
        onChange={(event) => update.mutate({ status: event.target.value as Ticket["status"] })}
      >
        {statuses.map((status) => (
          <option key={status} value={status}>
            {t(`statuses.${status}`)}
          </option>
        ))}
      </SelectField>
      <div>
        <SelectField
          label={t("ticket.assignee")}
          value={ticket.assignee?.id ?? ""}
          disabled={disabled}
          onChange={(event) => update.mutate({ assignee_id: event.target.value || null })}
        >
          <option value="">{t("ticket.unassigned")}</option>
          {assignees.map((user) => (
            <option key={user.id} value={user.id}>
              {user.name}
            </option>
          ))}
        </SelectField>
        {me && ticket.assignee?.id !== me.id && (
          <button
            type="button"
            className="mt-1 cursor-pointer text-sm text-accent underline"
            disabled={disabled}
            onClick={() => update.mutate({ assignee_id: me.id })}
          >
            {t("ticket.assignToMe")}
          </button>
        )}
      </div>
      <SelectField
        label={t("ticket.team")}
        value={ticket.team?.id ?? ""}
        disabled={disabled}
        onChange={(event) => update.mutate({ team_id: event.target.value || null })}
      >
        <option value="">{t("ticket.noTeam")}</option>
        {teams.map((team) => (
          <option key={team.id} value={team.id}>
            {team.name}
          </option>
        ))}
      </SelectField>
      <SelectField
        label={t("ticket.priority")}
        value={ticket.priority}
        disabled={disabled}
        onChange={(event) => update.mutate({ priority: event.target.value as Ticket["priority"] })}
      >
        {priorities.map((priority) => (
          <option key={priority} value={priority}>
            {t(`priorities.${priority}`)}
          </option>
        ))}
      </SelectField>
      <SelectField
        label={t("ticket.type")}
        value={ticket.type}
        disabled={disabled}
        onChange={(event) => update.mutate({ type: event.target.value as Ticket["type"] })}
      >
        {types.map((type) => (
          <option key={type} value={type}>
            {t(`types.${type}`)}
          </option>
        ))}
      </SelectField>
      <dl className="space-y-3 border-t border-line pt-4 text-sm">
        <Fact label={t("ticket.requester")}>{ticket.requester.name}</Fact>
        {ticket.customer_org && (
          <Fact label={t("ticket.customerOrg")}>{ticket.customer_org.name}</Fact>
        )}
        <Fact label={t("ticket.created")}>
          <Time value={ticket.created_at} />
        </Fact>
        {ticket.resolved_at && (
          <Fact label={t("ticket.resolved")}>
            <Time value={ticket.resolved_at} />
          </Fact>
        )}
      </dl>
    </aside>
  );
}

export function TicketPage() {
  const { t } = useTranslation();
  const { key } = route.useParams();
  const ticket = useQuery({
    queryKey: ["ticket", key, "detail"],
    queryFn: () => unwrap(api.GET("/api/v1/tickets/{key}", { params: { path: { key } } })),
  });

  return (
    <div className="space-y-4">
      <p className="text-sm text-muted">
        <Link to="/agent" className="text-accent underline">
          {t("ticket.back")}
        </Link>{" "}
        / {key}
      </p>
      <Loaded query={ticket} messages={{ 404: t("ticket.notFound") }}>
        {(data) => (
          // The key gives every ticket its own drafts.
          <div key={data.key} className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_16rem]">
            <title>{`${data.key} ${data.title}`}</title>
            <div className="min-w-0 space-y-8">
              <TicketText ticket={data} />
              <section aria-labelledby="activity" className="space-y-4">
                <h2 id="activity" className="font-semibold">
                  {t("ticket.activity")}
                </h2>
                <Timeline ticketKey={data.key} />
                <Composer ticketKey={data.key} />
              </section>
            </div>
            <TicketDetails ticket={data} />
          </div>
        )}
      </Loaded>
    </div>
  );
}
