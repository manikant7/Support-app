import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  api,
  customerOrgsQuery,
  teamsQuery,
  unwrap,
  type ProjectConfig,
  type Schemas,
} from "../../api";
import { DeleteDialog, List, Row } from "../../components/lists";
import { Time } from "../../components/Time";
import { Button, Dialog, ErrorAlert, Loaded } from "../../components/ui";
import { RuleEditor } from "./RuleEditor";
import { describeTrigger, type Rule } from "./rules";
import { useOnlyFresh, type EditSession } from "./SettingsForm";

const rulesKey = (projectKey: string) => ["projects", projectKey, "automation"];
const focus = (element: HTMLElement | null) => element?.focus();

const RUN_LIMIT = 50;
const outcomeColors: Record<Schemas["Outcome"], string> = {
  done: "text-ok",
  partly: "text-warning",
  failed: "text-danger",
};

/** What the rule did lately. */
function RunsDialog({ rule, onClose }: { rule: Rule; onClose: () => void }) {
  const { t } = useTranslation();
  const runs = useQuery({
    queryKey: ["automation-runs", rule.id],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/automation-rules/{rule_id}/runs", {
          params: { path: { rule_id: rule.id }, query: { limit: RUN_LIMIT } },
        }),
      ),
    staleTime: 0,
  });
  return (
    <Dialog title={t("automation.runsOf", { name: rule.name })} onClose={onClose}>
      <div className="space-y-4">
        <p className="text-sm text-muted">{t("automation.runsHint", { count: RUN_LIMIT })}</p>
        <Loaded query={runs}>
          {(data) =>
            data.length === 0 ? (
              <p className="text-sm">{t("automation.noRuns")}</p>
            ) : (
              <ul className="divide-y divide-line text-sm">
                {data.map((run) => (
                  <li key={run.id} className="space-y-0.5 py-2 wrap-anywhere">
                    <p>
                      <Link
                        to="/agent/tickets/$key"
                        params={{ key: run.ticket }}
                        className="text-accent underline"
                      >
                        {run.ticket}
                      </Link>{" "}
                      <span className={outcomeColors[run.outcome]}>
                        {t(`automation.outcomes.${run.outcome}`)}
                      </span>{" "}
                      <span className="text-muted">
                        <Time value={run.created_at} />
                      </span>
                    </p>
                    <p className="text-xs text-muted">
                      {t(`automation.triggerKinds.${run.event}`)}
                    </p>
                    {run.errors.map(({ action, error }) => (
                      <p key={action} className="text-xs text-danger">
                        {t("automation.places.action", { number: action + 1 })}: {error}
                      </p>
                    ))}
                  </li>
                ))}
              </ul>
            )
          }
        </Loaded>
        <div className="flex justify-end">
          <Button onClick={onClose}>{t("common.close")}</Button>
        </div>
      </div>
    </Dialog>
  );
}

function RuleList({
  projectKey,
  config,
  rules,
  onEdit,
}: {
  projectKey: string;
  config: ProjectConfig;
  rules: Rule[];
  onEdit: (rule: Rule) => void;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [deleting, setDeleting] = useState<Rule | null>(null);
  const [showing, setShowing] = useState<Rule | null>(null);
  const refresh = () => client.invalidateQueries({ queryKey: rulesKey(projectKey) });
  const enable = useMutation({
    mutationFn: (rule: Rule) =>
      unwrap(
        api.PUT("/api/v1/automation-rules/{rule_id}/enabled", {
          params: { path: { rule_id: rule.id } },
          body: { is_enabled: !rule.is_enabled },
        }),
      ),
    onSettled: refresh,
  });
  const order = useMutation({
    mutationFn: (ids: string[]) =>
      unwrap(
        api.PUT("/api/v1/projects/{key}/automation-rules/order", {
          params: { path: { key: projectKey } },
          body: { ids },
        }),
      ),
    onSuccess: (data) => client.setQueryData(rulesKey(projectKey), data),
    onError: refresh,
  });
  const move = (rule: Rule, by: 1 | -1) => {
    // The buttons stay enabled meanwhile, because disabled ones would lose the focus.
    if (order.isPending) return;
    const ids = rules.map(({ id }) => id);
    const from = ids.indexOf(rule.id);
    ids.splice(from, 1);
    ids.splice(from + by, 0, rule.id);
    order.mutate(ids);
  };
  return (
    <>
      <ErrorAlert
        error={order.error ?? enable.error}
        messages={{ 409: t("automation.orderConflict") }}
      />
      <List items={rules}>
        {(rule) => {
          const { name } = rule;
          return (
            <Row
              key={rule.id}
              title={name}
              detail={
                <>
                  {rule.triggers
                    .map((trigger) => describeTrigger(t, config, trigger))
                    .join(` ${t("automation.or")} `)}
                  {!rule.is_enabled && (
                    <span className="block font-semibold">{t("automation.off")}</span>
                  )}
                  {rule.problems.length > 0 && (
                    <span className="block font-semibold text-danger">
                      {t("automation.broken")}
                    </span>
                  )}
                  {rule.is_failing && (
                    <span className="block font-semibold text-danger">
                      {t("automation.failing")}
                    </span>
                  )}
                </>
              }
              actions={
                <div className="flex flex-wrap gap-2">
                  <Button
                    aria-label={t("settings.moveUp", { name })}
                    disabled={rule === rules[0]}
                    onClick={() => move(rule, -1)}
                  >
                    ↑
                  </Button>
                  <Button
                    aria-label={t("settings.moveDown", { name })}
                    disabled={rule === rules.at(-1)}
                    onClick={() => move(rule, 1)}
                  >
                    ↓
                  </Button>
                  <Button
                    aria-label={t(
                      rule.is_enabled ? "automation.turnOffName" : "automation.turnOnName",
                      { name },
                    )}
                    onClick={() => enable.mutate(rule)}
                  >
                    {t(rule.is_enabled ? "automation.turnOff" : "automation.turnOn")}
                  </Button>
                  <Button
                    aria-label={t("automation.runsOf", { name })}
                    onClick={() => setShowing(rule)}
                  >
                    {t("automation.runs")}
                  </Button>
                  <Button aria-label={t("admin.editName", { name })} onClick={() => onEdit(rule)}>
                    {t("common.edit")}
                  </Button>
                  <Button
                    aria-label={t("common.deleteName", { name })}
                    onClick={() => setDeleting(rule)}
                  >
                    {t("common.delete")}
                  </Button>
                </div>
              }
            />
          );
        }}
      </List>
      {showing && <RunsDialog rule={showing} onClose={() => setShowing(null)} />}
      {deleting && (
        <DeleteDialog
          name={deleting.name}
          refresh={rulesKey(projectKey)}
          remove={() =>
            unwrap(
              api.DELETE("/api/v1/automation-rules/{rule_id}", {
                params: { path: { rule_id: deleting.id } },
              }),
            )
          }
          onClose={() => setDeleting(null)}
        />
      )}
    </>
  );
}

/** The rules of a project, or the editor of one of them in their place. */
export function AutomationTab({
  projectKey,
  config,
  session,
}: {
  projectKey: string;
  config: ProjectConfig;
  session: EditSession;
}) {
  const { t } = useTranslation();
  const [editing, setEditing] = useState<Rule | "new" | null>(null);
  const [wasEditing, setWasEditing] = useState(false);
  const teams = useQuery(teamsQuery);
  const orgs = useQuery(customerOrgsQuery);
  const rules = useOnlyFresh(
    useQuery({
      queryKey: rulesKey(projectKey),
      queryFn: () =>
        unwrap(
          api.GET("/api/v1/projects/{key}/automation-rules", {
            params: { path: { key: projectKey } },
          }),
        ),
      staleTime: 0,
    }),
  );
  const open = (rule: Rule | "new") => {
    session.onEdit();
    setEditing(rule);
    setWasEditing(true);
  };

  if (editing && teams.data && orgs.data) {
    const rule = editing === "new" ? undefined : editing;
    return (
      <div className="space-y-4">
        {/* The button that had the focus is gone. */}
        <h2 ref={focus} tabIndex={-1} className="text-lg font-semibold wrap-anywhere outline-none">
          {rule ? t("admin.editName", { name: rule.name }) : t("automation.add")}
        </h2>
        <RuleEditor
          projectKey={projectKey}
          names={{ config, teams: teams.data, orgs: orgs.data }}
          rule={rule}
          session={{
            ...session,
            onSaved: () => {
              session.onSaved();
              setEditing(null);
            },
          }}
          onCancel={() => setEditing(null)}
        />
      </div>
    );
  }
  return (
    <div className="space-y-4">
      <p
        ref={wasEditing ? focus : undefined}
        tabIndex={-1}
        className="text-sm text-muted outline-none"
      >
        {t("automation.hint")}
      </p>
      {session.saved && (
        <p role="status" className="text-sm text-ok">
          {t("settings.saved")}
        </p>
      )}
      <Loaded
        query={{
          data: teams.data && orgs.data && rules.data,
          error: teams.error ?? orgs.error ?? rules.error,
          refetch: () => Promise.all([teams.refetch(), orgs.refetch(), rules.refetch()]),
        }}
      >
        {(data) => (
          <>
            <RuleList projectKey={projectKey} config={config} rules={data} onEdit={open} />
            <Button variant="primary" onClick={() => open("new")}>
              {t("automation.add")}
            </Button>
          </>
        )}
      </Loaded>
    </div>
  );
}
