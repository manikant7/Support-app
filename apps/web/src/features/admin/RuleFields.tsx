import { useTranslation } from "react-i18next";
import { usePlaceholderHint } from "../../components/placeholders";
import { control, SelectField, TextAreaField, TextField } from "../../components/ui";
import { categories, type StatusCategory } from "../tickets/shared";
import {
  changedFields,
  choicesFor,
  conditionFields,
  customField,
  hasText,
  isEmail,
  isTimed,
  needsValue,
  operatorsFor,
  triggerKinds,
  valueName,
  type ActionRow,
  type BuiltInField,
  type Choice,
  type ConditionRow,
  type Names,
  type Operator,
  type TriggerKind,
  type TriggerRow,
} from "./rules";

interface Props<T> {
  row: T;
  names: Names;
  onChange: (values: Partial<T>) => void;
}

const MAX_HOURS = 365 * 24;
export const wide = "min-w-40 flex-1";

/** `value` stays an option even if it cannot be chosen any more. */
function Options({ choices, value }: { choices: Choice[]; value: string }) {
  const { t } = useTranslation();
  const isGone = value !== "" && !choices.some((choice) => choice.value === value);
  return (
    <>
      {isGone && <option value={value}>{valueName(t, choices, value)}</option>}
      {choices.map((choice) => (
        <option key={choice.value} value={choice.value}>
          {choice.label}
        </option>
      ))}
    </>
  );
}

/** The names of fields. Those of the project itself come last. */
function FieldOptions({
  names,
  builtIn,
  value,
}: {
  names: Names;
  builtIn: readonly BuiltInField[];
  value: string;
}) {
  const { t } = useTranslation();
  const isGone = value.startsWith("custom:") && !customField(names.config, value);
  return (
    <>
      {isGone && <option value={value}>{t("automation.gone")}</option>}
      {builtIn.map((field) => (
        <option key={field} value={field}>
          {t(`automation.fields.${field}`)}
        </option>
      ))}
      {names.config.fields.map((field) => (
        <option key={field.id} value={`custom:${field.id}`}>
          {field.name}
        </option>
      ))}
    </>
  );
}

export function TriggerFields({ row, names, onChange }: Props<TriggerRow>) {
  const { t } = useTranslation();
  return (
    <>
      <div className={wide}>
        <SelectField
          label={t("automation.event")}
          value={row.kind}
          onChange={(event) => onChange({ kind: event.target.value as TriggerKind })}
        >
          {triggerKinds.map((kind) => (
            <option key={kind} value={kind}>
              {t(`automation.triggerKinds.${kind}`)}
            </option>
          ))}
        </SelectField>
      </div>
      {row.kind === "changed" && (
        <div className={wide}>
          <SelectField
            label={t("automation.field")}
            value={row.field}
            onChange={(event) => onChange({ field: event.target.value })}
          >
            <option value="">{t("automation.anyField")}</option>
            <FieldOptions names={names} builtIn={changedFields} value={row.field} />
          </SelectField>
        </div>
      )}
      {row.kind === "in_category" && (
        <div className={wide}>
          <SelectField
            label={t("automation.fields.category")}
            value={row.category}
            onChange={(event) => onChange({ category: event.target.value as StatusCategory })}
          >
            {categories.map((category) => (
              <option key={category} value={category}>
                {t(`categories.${category}`)}
              </option>
            ))}
          </SelectField>
        </div>
      )}
      {isTimed(row.kind) && (
        <div className="w-28">
          <TextField
            label={t("automation.hours")}
            type="number"
            min={1}
            max={MAX_HOURS}
            required
            value={row.hours}
            onChange={(event) => onChange({ hours: event.target.value })}
          />
        </div>
      )}
    </>
  );
}

/** One or more values, of which any is enough. There is always an empty place for another one. */
function ValueFields({ row, names, onChange }: Props<ConditionRow>) {
  const { t } = useTranslation();
  const choices = choicesFor(t, names, row.field);
  const custom = customField(names.config, row.field);
  const isFull = row.values.length > 0 && custom?.type === "checkbox";
  const values = row.values.at(-1) === "" || isFull ? row.values : [...row.values, ""];
  const replace = (index: number, value: string) =>
    onChange({ values: values.map((old, other) => (other === index ? value : old)) });
  return (
    <ul className="flex flex-wrap items-center gap-2 text-sm">
      {values.map((value, index) => {
        const shared = {
          className: control,
          "aria-label": t(index === 0 ? "automation.value" : "automation.anotherValue"),
          value,
          required: index === 0 && values.every((other) => other.trim() === ""),
        };
        return (
          // Values have no other identity than their place.
          <li key={index} className="flex min-w-40 flex-1 items-center gap-2">
            {index > 0 && <span className="text-muted">{t("automation.or")}</span>}
            {choices ? (
              <select {...shared} onChange={(event) => replace(index, event.target.value)}>
                <option value="">{index === 0 ? t("common.choose") : "–"}</option>
                <Options choices={choices} value={value} />
              </select>
            ) : (
              <input
                {...shared}
                type={custom?.type === "number" || custom?.type === "date" ? custom.type : "text"}
                step="any"
                maxLength={2000}
                onChange={(event) => replace(index, event.target.value)}
              />
            )}
          </li>
        );
      })}
    </ul>
  );
}

export function ConditionFields({ row, names, onChange }: Props<ConditionRow>) {
  const { t } = useTranslation();
  return (
    <>
      <div className="flex flex-wrap gap-3">
        <div className={wide}>
          <SelectField
            label={t("automation.field")}
            value={row.field}
            onChange={(event) => {
              const field = event.target.value;
              const [operator = "is"] = operatorsFor(field);
              onChange({ field, operator, values: [] });
            }}
          >
            <FieldOptions names={names} builtIn={conditionFields} value={row.field} />
          </SelectField>
        </div>
        <div className={wide}>
          <SelectField
            label={t("automation.comparison")}
            value={row.operator}
            onChange={(event) => onChange({ operator: event.target.value as Operator })}
          >
            {operatorsFor(row.field).map((operator) => (
              <option key={operator} value={operator}>
                {t(`automation.operators.${operator}`)}
              </option>
            ))}
          </SelectField>
        </div>
      </div>
      {needsValue(row.operator) && <ValueFields row={row} names={names} onChange={onChange} />}
      {row.operator.startsWith("contains") && (
        <p className="text-xs text-muted">{t("automation.wordsHint")}</p>
      )}
    </>
  );
}

/** What an action needs to know apart from its kind. */
export function ActionFields({ row, names, onChange }: Props<ActionRow>) {
  const { t } = useTranslation();
  const placeholderHint = usePlaceholderHint();
  const { kind } = row;
  const isField = kind === "field";
  const custom = isField ? customField(names.config, `custom:${row.target}`) : undefined;
  const valueChoices =
    kind === "priority" || custom
      ? choicesFor(t, names, custom ? `custom:${custom.id}` : kind)
      : null;
  const targets = isField
    ? names.config.fields.map(({ id, name }) => ({ value: id, label: name }))
    : kind === "priority"
      ? null
      : choicesFor(t, names, kind === "email_team" ? "team" : kind);
  const canBeNobody = kind === "assignee" || kind === "team";
  return (
    <>
      <div className="flex flex-wrap gap-3 empty:hidden">
        {targets && (
          <div className={wide}>
            <SelectField
              label={t(isField ? "automation.field" : "automation.value")}
              required={!canBeNobody}
              value={row.target}
              onChange={(event) => onChange({ target: event.target.value, value: "" })}
            >
              <option value="">{t(canBeNobody ? "automation.nobody" : "common.choose")}</option>
              <Options choices={targets} value={row.target} />
            </SelectField>
          </div>
        )}
        {valueChoices && (
          <div className={wide}>
            <SelectField
              label={t("automation.value")}
              required={!custom || custom.required}
              value={row.value}
              onChange={(event) => onChange({ value: event.target.value })}
            >
              <option value="">
                {t(!custom || custom.required ? "common.choose" : "automation.emptied")}
              </option>
              <Options choices={valueChoices} value={row.value} />
            </SelectField>
          </div>
        )}
        {custom && !valueChoices && (
          <div className={wide}>
            <TextField
              label={t("automation.value")}
              hint={custom.required ? undefined : t("automation.emptiedHint")}
              required={custom.required}
              type={custom.type}
              step="any"
              maxLength={2000}
              value={row.value}
              onChange={(event) => onChange({ value: event.target.value })}
            />
          </div>
        )}
      </div>
      {isEmail(kind) && (
        <TextField
          label={t("automation.subject")}
          required
          maxLength={200}
          value={row.subject}
          onChange={(event) => onChange({ subject: event.target.value })}
        />
      )}
      {hasText(kind) && (
        <TextAreaField
          label={t("automation.text")}
          hint={placeholderHint}
          required
          rows={4}
          maxLength={10_000}
          value={row.text}
          onChange={(event) => onChange({ text: event.target.value })}
        />
      )}
    </>
  );
}
