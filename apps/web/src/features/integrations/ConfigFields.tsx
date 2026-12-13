import { useTranslation } from "react-i18next";
import { CheckboxField, SelectField, TextField } from "../../components/ui";
import type { ConfigField } from "./configSchema";
import type { Connection } from "./queries";

const asText = (value: unknown) =>
  typeof value === "string" || typeof value === "number" ? String(value) : "";

/** The settings of a connector, as it describes them. */
export function ConfigFields({
  fields,
  connection,
}: {
  fields: ConfigField[];
  /** The one that is edited. */
  connection?: Connection;
}) {
  const { t } = useTranslation();
  return fields.map((field) => {
    const name = `config.${field.name}`;
    const value = connection ? connection.config[field.name] : field.initial;
    const label = field.required ? field.title : `${field.title} (${t("common.optional")})`;
    switch (field.kind) {
      case "boolean":
        return (
          <CheckboxField
            key={name}
            name={name}
            label={field.title}
            hint={field.hint}
            defaultChecked={value === true}
          />
        );
      case "select":
        return (
          <SelectField
            key={name}
            name={name}
            label={label}
            hint={field.hint}
            defaultValue={asText(value)}
            required={field.required}
          >
            {(!field.required || value === undefined) && (
              <option value="">{t("common.notSet")}</option>
            )}
            {field.options.map((option) => (
              <option key={option} value={option}>
                {option}
              </option>
            ))}
          </SelectField>
        );
      case "number":
        return (
          <TextField
            key={name}
            type="number"
            name={name}
            label={label}
            hint={field.hint}
            defaultValue={asText(value)}
            required={field.required}
            min={field.min}
            max={field.max}
            step={field.step}
          />
        );
      case "secret": {
        const isStored = connection?.stored_secrets.includes(field.name) ?? false;
        const stored = isStored ? t("integrations.config.stored") : "";
        return (
          <div key={name} className="space-y-2">
            <TextField
              type="password"
              // Not a password of this site, so browsers must neither fill in nor offer to save it.
              autoComplete="new-password"
              name={name}
              label={label}
              hint={[stored, field.hint].filter(Boolean).join(" ")}
              required={field.required && !isStored}
            />
            {isStored && !field.required && (
              <CheckboxField
                name={`clear.${field.name}`}
                label={t("integrations.config.clear", { name: field.title })}
              />
            )}
          </div>
        );
      }
      default:
        return (
          <TextField
            key={name}
            name={name}
            label={label}
            hint={field.hint}
            defaultValue={asText(value)}
            required={field.required}
            maxLength={5000}
          />
        );
    }
  });
}
