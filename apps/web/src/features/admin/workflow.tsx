import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api, unwrap, type ProjectConfig, type Schemas } from "../../api";
import { Button, CheckboxField, SelectField, TextAreaField, TextField } from "../../components/ui";
import { categories, type StatusCategory } from "../tickets/shared";
import { card, hasDuplicates, RowActions, SettingsForm, type EditSession } from "./SettingsForm";
import { useRows } from "./useRows";

interface TabProps {
  projectKey: string;
  config: ProjectConfig;
  session: EditSession;
}

interface StatusRow {
  id: string | null;
  name: string;
  category: StatusCategory;
  /** The `uid`s of the statuses that tickets can go to from here. */
  next: number[];
}

export function WorkflowTab({ projectKey, config, session }: TabProps) {
  const { t } = useTranslation();
  const { workflow } = config;
  const [restricted, setRestricted] = useState(workflow.restrict_transitions);
  const list = useRows<StatusRow>(
    workflow.statuses.map((status) => ({
      ...status,
      next: status.next.map((id) => workflow.statuses.findIndex((other) => other.id === id)),
    })),
  );
  const has = (...wanted: StatusCategory[]) =>
    list.rows.some((row) => wanted.includes(row.category));
  return (
    <SettingsForm
      hint={t("settings.workflowHint")}
      refresh={[["projects"], ["tickets"], ["ticket"]]}
      session={session}
      validate={() => {
        if (hasDuplicates(list.rows)) return t("settings.duplicate");
        return has("new") && has("open") && has("resolved", "closed")
          ? null
          : t("settings.missingCategory");
      }}
      save={() =>
        unwrap(
          api.PUT("/api/v1/projects/{key}/workflow", {
            params: { path: { key: projectKey } },
            body: {
              restrict_transitions: restricted,
              statuses: list.rows.map(({ id, name, category, next }) => ({
                id,
                name,
                category,
                next: next
                  .map((uid) => list.rows.findIndex((row) => row.uid === uid))
                  .filter((position) => position >= 0),
              })),
            },
          }),
        )
      }
    >
      <ol className="space-y-3">
        {list.rows.map((row) => (
          <li key={row.uid} className={`${card} space-y-3`}>
            <div className="flex flex-wrap items-end gap-3">
              <div className="min-w-40 flex-1">
                <TextField
                  label={t("common.name")}
                  value={row.name}
                  maxLength={50}
                  required
                  onChange={(event) => list.change(row.uid, { name: event.target.value })}
                />
              </div>
              <div className="min-w-40 flex-1">
                <SelectField
                  label={t("settings.meaning")}
                  value={row.category}
                  disabled={row.id !== null}
                  onChange={(event) =>
                    list.change(row.uid, { category: event.target.value as StatusCategory })
                  }
                >
                  {categories.map((category) => (
                    <option key={category} value={category}>
                      {t(`categories.${category}`)}
                    </option>
                  ))}
                </SelectField>
              </div>
              <RowActions list={list} row={row} name={row.name} />
            </div>
            {restricted && (
              <fieldset>
                <legend className="mb-1 text-xs text-muted">
                  {t("settings.next", { name: row.name })}
                </legend>
                <div className="flex flex-wrap gap-x-4 gap-y-1">
                  {list.rows
                    .filter((other) => other.uid !== row.uid)
                    .map((other) => (
                      <CheckboxField
                        key={other.uid}
                        label={other.name || t("settings.unnamed")}
                        checked={row.next.includes(other.uid)}
                        onChange={(event) =>
                          list.change(row.uid, {
                            next: event.target.checked
                              ? [...row.next, other.uid]
                              : row.next.filter((uid) => uid !== other.uid),
                          })
                        }
                      />
                    ))}
                </div>
              </fieldset>
            )}
          </li>
        ))}
      </ol>
      <Button onClick={() => list.add({ id: null, name: "", category: "open", next: [] })}>
        {t("settings.addStatus")}
      </Button>
      <CheckboxField
        label={t("settings.restrict")}
        hint={t("settings.restrictHint")}
        checked={restricted}
        onChange={(event) => setRestricted(event.target.checked)}
      />
    </SettingsForm>
  );
}

export function TypesTab({ projectKey, config, session }: TabProps) {
  const { t } = useTranslation();
  const list = useRows<{ id: string | null; name: string }>(config.types);
  return (
    <SettingsForm
      hint={t("settings.typesHint")}
      refresh={[["projects"], ["tickets"], ["ticket"]]}
      session={session}
      validate={() => {
        if (list.rows.length === 0) return t("settings.noTypes");
        return hasDuplicates(list.rows) ? t("settings.duplicate") : null;
      }}
      save={() =>
        unwrap(
          api.PUT("/api/v1/projects/{key}/types", {
            params: { path: { key: projectKey } },
            body: { types: list.rows.map(({ id, name }) => ({ id, name })) },
          }),
        )
      }
    >
      <ol className="space-y-3">
        {list.rows.map((row) => (
          <li key={row.uid} className={`${card} flex flex-wrap items-end gap-3`}>
            <div className="min-w-40 flex-1">
              <TextField
                label={t("common.name")}
                value={row.name}
                maxLength={50}
                required
                onChange={(event) => list.change(row.uid, { name: event.target.value })}
              />
            </div>
            <RowActions list={list} row={row} name={row.name} />
          </li>
        ))}
      </ol>
      <Button onClick={() => list.add({ id: null, name: "" })}>{t("settings.addType")}</Button>
    </SettingsForm>
  );
}

type FieldType = Schemas["FieldType"];
const fieldTypes: FieldType[] = ["text", "number", "date", "select", "checkbox"];

interface FieldRow {
  id: string | null;
  name: string;
  hint: string;
  type: FieldType;
  /** One option per line. */
  options: string;
  required: boolean;
  customer_visible: boolean;
}

const newField: FieldRow = {
  id: null,
  name: "",
  hint: "",
  type: "text",
  options: "",
  required: false,
  customer_visible: false,
};

const splitLines = (value: string) =>
  value
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);

export function FieldsTab({ projectKey, config, session }: TabProps) {
  const { t } = useTranslation();
  const list = useRows<FieldRow>(
    config.fields.map((field) => ({ ...field, options: field.options.join("\n") })),
  );
  return (
    <SettingsForm
      hint={t("settings.fieldsHint")}
      refresh={[["projects"], ["ticket"], ["catalog"]]}
      session={session}
      validate={() => {
        const options = list.rows.map((row) => splitLines(row.options).map((name) => ({ name })));
        return hasDuplicates(list.rows) || options.some(hasDuplicates)
          ? t("settings.duplicate")
          : null;
      }}
      save={() =>
        unwrap(
          api.PUT("/api/v1/projects/{key}/fields", {
            params: { path: { key: projectKey } },
            body: {
              fields: list.rows.map((row) => ({
                id: row.id,
                name: row.name,
                hint: row.hint,
                type: row.type,
                options: row.type === "select" ? splitLines(row.options) : [],
                required: row.required,
                customer_visible: row.customer_visible,
              })),
            },
          }),
        )
      }
    >
      {list.rows.length === 0 && <p className="text-sm">{t("settings.noFields")}</p>}
      <ol className="space-y-3">
        {list.rows.map((row) => (
          <li key={row.uid} className={`${card} space-y-3`}>
            <div className="flex flex-wrap items-end gap-3">
              <div className="min-w-40 flex-1">
                <TextField
                  label={t("common.name")}
                  value={row.name}
                  maxLength={50}
                  required
                  onChange={(event) => list.change(row.uid, { name: event.target.value })}
                />
              </div>
              <div className="min-w-32 flex-1">
                <SelectField
                  label={t("settings.kind")}
                  value={row.type}
                  disabled={row.id !== null}
                  onChange={(event) =>
                    list.change(row.uid, { type: event.target.value as FieldType })
                  }
                >
                  {fieldTypes.map((type) => (
                    <option key={type} value={type}>
                      {t(`settings.kinds.${type}`)}
                    </option>
                  ))}
                </SelectField>
              </div>
              <RowActions list={list} row={row} name={row.name} />
            </div>
            <TextField
              label={`${t("settings.fieldHint")} (${t("common.optional")})`}
              value={row.hint}
              maxLength={200}
              onChange={(event) => list.change(row.uid, { hint: event.target.value })}
            />
            {row.type === "select" && (
              <TextAreaField
                label={t("settings.options")}
                rows={4}
                value={row.options}
                required
                onChange={(event) => list.change(row.uid, { options: event.target.value })}
              />
            )}
            <div className="flex flex-wrap gap-x-6 gap-y-2">
              {row.type !== "checkbox" && (
                <CheckboxField
                  label={t("settings.required")}
                  checked={row.required}
                  onChange={(event) => list.change(row.uid, { required: event.target.checked })}
                />
              )}
              <CheckboxField
                label={t("settings.customerVisible")}
                checked={row.customer_visible}
                onChange={(event) =>
                  list.change(row.uid, { customer_visible: event.target.checked })
                }
              />
            </div>
          </li>
        ))}
      </ol>
      <Button onClick={() => list.add(newField)}>{t("settings.addField")}</Button>
    </SettingsForm>
  );
}
