import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import type { CustomField } from "../api";
import { CheckboxField, SelectField, text, TextField } from "./ui";

export type FieldValue = string | number | boolean | null;

const inputName = (field: CustomField) => `custom:${field.id}`;

/** Form controls for custom fields. Read them with `readCustomFields` on submit. */
export function CustomFieldInputs({
  fields,
  values = {},
}: {
  fields: CustomField[];
  values?: Record<string, unknown>;
}) {
  const { t } = useTranslation();
  return fields.map((field) => {
    const value = values[field.id];
    const label = field.required ? field.name : `${field.name} (${t("common.optional")})`;
    const shared = { name: inputName(field), hint: field.hint || undefined };
    if (field.type === "checkbox") {
      return (
        <CheckboxField
          key={field.id}
          {...shared}
          label={field.name}
          defaultChecked={value === true}
        />
      );
    }
    const defaultValue =
      typeof value === "string" || typeof value === "number" ? String(value) : "";
    if (field.type === "select") {
      return (
        <SelectField
          key={field.id}
          {...shared}
          label={label}
          required={field.required}
          defaultValue={defaultValue}
        >
          <option value="">{t("common.choose")}</option>
          {/* An option that was removed since then is still this ticket's value. */}
          {defaultValue && !field.options.includes(defaultValue) && (
            <option value={defaultValue}>{defaultValue}</option>
          )}
          {field.options.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </SelectField>
      );
    }
    return (
      <TextField
        key={field.id}
        {...shared}
        label={label}
        required={field.required}
        defaultValue={defaultValue}
        type={field.type}
        step={field.type === "number" ? "any" : undefined}
        maxLength={field.type === "text" ? 2000 : undefined}
      />
    );
  });
}

/** What `CustomFieldInputs` hold, by field ID. Empty ones are null. */
export function readCustomFields(
  form: FormData,
  fields: CustomField[],
): Record<string, FieldValue> {
  return Object.fromEntries(
    fields.map((field): [string, FieldValue] => {
      const name = inputName(field);
      if (field.type === "checkbox") return [field.id, form.has(name)];
      const value = text(form, name).trim();
      if (value === "") return [field.id, null];
      return [field.id, field.type === "number" ? Number(value) : value];
    }),
  );
}

/** A value as text, or null if there is none. */
export function formatCustomField(
  t: TFunction,
  locale: string,
  field: CustomField,
  value: unknown,
): string | null {
  if (typeof value === "boolean") return t(value ? "common.yes" : "common.no");
  if (typeof value === "number") return value.toLocaleString(locale);
  if (typeof value !== "string") return null;
  if (field.type !== "date") return value;
  // A date is the same day everywhere, so it must not be moved to the local time zone.
  return new Date(value).toLocaleDateString(locale, { dateStyle: "medium", timeZone: "UTC" });
}
