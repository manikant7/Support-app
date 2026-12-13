import { useMutation } from "@tanstack/react-query";
import { useId, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { api, unwrap } from "../../api";
import { Markdown } from "../../components/Markdown";
import { findUnknownPlaceholder } from "../../components/placeholders";
import {
  Alert,
  Button,
  CheckboxField,
  ErrorAlert,
  SelectField,
  TextField,
} from "../../components/ui";
import { ActionFields, ConditionFields, TriggerFields, wide } from "./RuleFields";
import {
  actionKinds,
  describeAction,
  describeCondition,
  fromRows,
  hasText,
  isTimed,
  newAction,
  newCondition,
  newTrigger,
  toRows,
  type ActionKind,
  type ActionRow,
  type ConditionRow,
  type Names,
  type Rule,
  type RuleIn,
  type TriggerRow,
} from "./rules";
import { card, RowActions, SettingsForm, type EditSession } from "./SettingsForm";
import { useRows } from "./useRows";

const MAX_TRIGGERS = 20;
const MAX_CONDITIONS = 30;
const MAX_ACTIONS = 30;

function Section({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  const hintId = useId();
  return (
    <fieldset className="min-w-0 space-y-3" aria-describedby={hint && hintId}>
      <legend className="mb-1 font-semibold">{title}</legend>
      {hint && (
        <p id={hintId} className="text-sm text-muted">
          {hint}
        </p>
      )}
      {children}
    </fieldset>
  );
}

function Broken({ row }: { row: { broken: boolean } }) {
  const { t } = useTranslation();
  return row.broken && <p className="text-sm text-danger">{t("automation.brokenRow")}</p>;
}

function RemoveButton({ name, onClick }: { name: string; onClick: () => void }) {
  const { t } = useTranslation();
  return (
    <Button aria-label={t("settings.remove", { name })} onClick={onClick}>
      ✕
    </Button>
  );
}

/** Shows what the rule would do with a ticket, without saving or changing anything. */
function Trial({
  projectKey,
  names,
  makeRule,
}: {
  projectKey: string;
  names: Names;
  makeRule: () => RuleIn;
}) {
  const { t } = useTranslation();
  const [ticket, setTicket] = useState("");
  const trial = useMutation({
    mutationFn: async () => {
      const rule = makeRule();
      const key = ticket.trim().toUpperCase();
      const result = await unwrap(
        api.POST("/api/v1/projects/{key}/automation-rules/try", {
          params: { path: { key: projectKey } },
          body: { rule, ticket: key },
        }),
      );
      // The rule may be edited further while its result is still shown.
      return { rule, key, ...result };
    },
  });
  return (
    <section className="space-y-3 border-t border-line pt-4">
      <h3 className="font-semibold">{t("automation.try")}</h3>
      <p className="text-sm text-muted">{t("automation.tryHint")}</p>
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          trial.mutate();
        }}
      >
        <div className="w-48">
          <TextField
            label={t("automation.tryTicket")}
            placeholder={`${projectKey}-1`}
            required
            maxLength={30}
            value={ticket}
            onChange={(event) => setTicket(event.target.value)}
          />
        </div>
        <Button type="submit" disabled={trial.isPending}>
          {t("automation.try")}
        </Button>
      </form>
      <ErrorAlert
        error={trial.error}
        messages={{ 404: t("automation.tryNotFound"), 422: t("automation.tryIncomplete") }}
      />
      <div role="status" className="space-y-2 text-sm">
        {trial.data && (
          <>
            <p className="font-medium">
              {t(trial.data.matches ? "automation.wouldAct" : "automation.wouldNotAct", {
                key: trial.data.key,
              })}
            </p>
            <ul className="space-y-1">
              {trial.data.rule.conditions?.map((condition, index) => (
                <li key={index} className="wrap-anywhere">
                  {describeCondition(t, names, condition)}:{" "}
                  {trial.data.conditions[index] ? (
                    <span className="text-ok">{t("automation.met")}</span>
                  ) : (
                    <span className="text-danger">{t("automation.notMet")}</span>
                  )}
                </li>
              ))}
            </ul>
            <ol className="list-decimal space-y-2 pl-5">
              {trial.data.actions.map(({ error, subject, text }, index) => {
                const action = trial.data.rule.actions[index];
                return (
                  <li key={index} className="wrap-anywhere">
                    {action && describeAction(t, names, action)}
                    {error !== null && (
                      <p className="text-danger">{t("automation.wouldFail", { error })}</p>
                    )}
                    {subject !== null && <p className="font-medium">{subject}</p>}
                    {text !== null && (
                      <div className={card}>
                        <Markdown>{text}</Markdown>
                      </div>
                    )}
                  </li>
                );
              })}
            </ol>
          </>
        )}
      </div>
    </section>
  );
}

/** Adds a rule, or edits `rule`. */
export function RuleEditor({
  projectKey,
  names,
  rule,
  session,
  onCancel,
}: {
  projectKey: string;
  names: Names;
  rule?: Rule;
  session: EditSession;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const initial = rule
    ? toRows(rule)
    : { triggers: [newTrigger], conditions: [], actions: [newAction] };
  const [name, setName] = useState(rule?.name ?? "");
  const [isEnabled, setIsEnabled] = useState(rule?.is_enabled ?? true);
  const [matchAny, setMatchAny] = useState(rule?.match_any ?? false);
  const triggers = useRows<TriggerRow>(initial.triggers);
  const conditions = useRows<ConditionRow>(initial.conditions);
  const actions = useRows<ActionRow>(initial.actions);

  const makeRule = (): RuleIn => ({
    name,
    is_enabled: isEnabled,
    match_any: matchAny,
    ...fromRows(names.config, {
      triggers: triggers.rows,
      conditions: conditions.rows,
      actions: actions.rows,
    }),
  });
  const validate = () => {
    if (triggers.rows.length === 0) return t("automation.noTrigger");
    if (triggers.rows.filter((row) => isTimed(row.kind)).length > 1) return t("automation.oneTime");
    if (actions.rows.length === 0) return t("automation.noAction");
    if ([...triggers.rows, ...conditions.rows, ...actions.rows].some((row) => row.broken)) {
      return t("automation.stillBroken");
    }
    for (const { kind, subject, text } of actions.rows) {
      const unknown = hasText(kind) && findUnknownPlaceholder(`${subject}\n${text}`);
      if (unknown) return t("automation.unknownPlaceholder", { name: unknown });
    }
    return null;
  };
  const save = () => {
    const body = makeRule();
    if (!rule) {
      return unwrap(
        api.POST("/api/v1/projects/{key}/automation-rules", {
          params: { path: { key: projectKey } },
          body,
        }),
      );
    }
    return unwrap(
      api.PUT("/api/v1/automation-rules/{rule_id}", {
        params: { path: { rule_id: rule.id } },
        body,
      }),
    );
  };

  return (
    <div className="space-y-6">
      <SettingsForm
        hint={t("automation.editorHint")}
        refresh={[["projects", projectKey, "automation"]]}
        session={session}
        validate={validate}
        save={save}
      >
        {rule && rule.problems.length > 0 && <Alert>{t("automation.broken")}</Alert>}
        <TextField
          label={t("common.name")}
          value={name}
          maxLength={200}
          required
          onChange={(event) => setName(event.target.value)}
        />
        <CheckboxField
          label={t("automation.enabled")}
          checked={isEnabled}
          onChange={(event) => setIsEnabled(event.target.checked)}
        />

        <Section title={t("automation.when")} hint={t("automation.whenHint")}>
          <ul className="space-y-3">
            {triggers.rows.map((row, index) => (
              <li key={row.uid} className={`${card} space-y-2`}>
                <div className="flex flex-wrap items-end gap-3">
                  <TriggerFields
                    row={row}
                    names={names}
                    onChange={(values) => triggers.change(row.uid, { ...values, broken: false })}
                  />
                  <RemoveButton
                    name={t("automation.places.trigger", { number: index + 1 })}
                    onClick={() => triggers.remove(row.uid)}
                  />
                </div>
                <Broken row={row} />
              </li>
            ))}
          </ul>
          <Button
            disabled={triggers.rows.length >= MAX_TRIGGERS}
            onClick={() => triggers.add(newTrigger)}
          >
            {t("automation.addTrigger")}
          </Button>
        </Section>

        <Section
          title={t("automation.if")}
          hint={conditions.rows.length === 0 ? t("automation.noConditions") : undefined}
        >
          {conditions.rows.length > 1 && (
            <div className="max-w-xs">
              <SelectField
                label={t("automation.howMany")}
                value={matchAny ? "any" : "all"}
                onChange={(event) => setMatchAny(event.target.value === "any")}
              >
                <option value="all">{t("automation.all")}</option>
                <option value="any">{t("automation.any")}</option>
              </SelectField>
            </div>
          )}
          <ul className="space-y-3">
            {conditions.rows.map((row, index) => (
              <li key={row.uid} className={`${card} flex items-end gap-3`}>
                <div className="min-w-0 flex-1 space-y-2">
                  <ConditionFields
                    row={row}
                    names={names}
                    onChange={(values) => conditions.change(row.uid, { ...values, broken: false })}
                  />
                  <Broken row={row} />
                </div>
                <RemoveButton
                  name={t("automation.places.condition", { number: index + 1 })}
                  onClick={() => conditions.remove(row.uid)}
                />
              </li>
            ))}
          </ul>
          <Button
            disabled={conditions.rows.length >= MAX_CONDITIONS}
            onClick={() => conditions.add(newCondition)}
          >
            {t("automation.addCondition")}
          </Button>
        </Section>

        <Section title={t("automation.then")} hint={t("automation.thenHint")}>
          <ol className="space-y-3">
            {actions.rows.map((row, index) => {
              const change = (values: Partial<ActionRow>) =>
                actions.change(row.uid, { ...values, broken: false });
              return (
                <li key={row.uid} className={`${card} space-y-3`}>
                  <div className="flex flex-wrap items-end gap-3">
                    <div className={wide}>
                      <SelectField
                        label={t("automation.action")}
                        value={row.kind}
                        onChange={(event) =>
                          change({
                            kind: event.target.value as ActionKind,
                            target: "",
                            value: "",
                          })
                        }
                      >
                        {actionKinds.map((kind) => (
                          <option key={kind} value={kind}>
                            {t(`automation.actionKinds.${kind}`)}
                          </option>
                        ))}
                      </SelectField>
                    </div>
                    <RowActions
                      list={actions}
                      row={row}
                      name={t("automation.places.action", { number: index + 1 })}
                    />
                  </div>
                  <ActionFields row={row} names={names} onChange={change} />
                  <Broken row={row} />
                </li>
              );
            })}
          </ol>
          <Button
            disabled={actions.rows.length >= MAX_ACTIONS}
            onClick={() => actions.add(newAction)}
          >
            {t("automation.addAction")}
          </Button>
        </Section>
      </SettingsForm>
      <Trial projectKey={projectKey} names={names} makeRule={makeRule} />
      <Button onClick={onCancel}>{t("automation.backToRules")}</Button>
    </div>
  );
}
