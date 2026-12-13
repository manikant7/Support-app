import { useTranslation } from "react-i18next";
import { Button, SelectField } from "../../components/ui";
import { fittingFields, mapTo, ways } from "./mappingRules";
import {
  conflictRules,
  directions,
  type ConflictRule,
  type Direction,
  type LocalField,
  type Mapping,
  type RemoteField,
} from "./queries";
import { ValueTable } from "./ValueTable";

/** One field of ours, its counterpart, and how their values are translated. */
export function MappingRow({
  name,
  local,
  mapping,
  mappings,
  remoteFields,
  direction,
  system,
  onChange,
  onRemove,
}: {
  name: string;
  local: LocalField;
  mapping: Mapping;
  /** All of them, because each remote field can only be used once. */
  mappings: Mapping[];
  remoteFields: RemoteField[];
  /** Of the link. */
  direction: Direction;
  /** The name of the connection. */
  system: string;
  onChange: (mapping: Mapping) => void;
  onRemove: () => void;
}) {
  const { t } = useTranslation();
  const remote = remoteFields.find((field) => field.id === mapping.remote_field);
  const { incoming, outgoing } = ways(direction, mapping.direction ?? "both", remote);
  const isReadOnly = remote !== undefined && !remote.writable;
  // Only used to create tickets.
  const isRequester = local.id === "requester";

  return (
    <section aria-label={name} className="space-y-3 rounded border border-line bg-surface p-3">
      <div className="flex items-center justify-between gap-3">
        <h3 className="min-w-0 font-medium wrap-anywhere">{name}</h3>
        <Button aria-label={t("settings.remove", { name })} onClick={onRemove}>
          ✕
        </Button>
      </div>
      <div className="grid gap-3 sm:grid-cols-3">
        <SelectField
          label={t("integrations.mapping.theirField", { system })}
          hint={isRequester ? t("integrations.mapping.requesterHint") : undefined}
          value={remote?.id ?? ""}
          required
          onChange={(event) => {
            const chosen = remoteFields.find((field) => field.id === event.target.value);
            if (chosen) onChange(mapTo(local, chosen, mapping));
          }}
        >
          {!remote && <option value="">{t("integrations.mapping.gone")}</option>}
          {fittingFields(local, mappings, remoteFields).map((field) => (
            <option key={field.id} value={field.id}>
              {field.name}
            </option>
          ))}
        </SelectField>
        <SelectField
          label={t("integrations.mapping.direction")}
          hint={isReadOnly ? t("integrations.mapping.readOnly", { system }) : undefined}
          value={isReadOnly ? "in" : mapping.direction}
          disabled={isReadOnly}
          onChange={(event) => onChange({ ...mapping, direction: event.target.value as Direction })}
        >
          {directions.map((item) => (
            <option key={item} value={item}>
              {t(`integrations.directions.${item}`)}
            </option>
          ))}
        </SelectField>
        {incoming && outgoing && !isRequester && (
          <SelectField
            label={t("integrations.mapping.conflict")}
            value={mapping.conflict}
            onChange={(event) =>
              onChange({ ...mapping, conflict: event.target.value as ConflictRule })
            }
          >
            {conflictRules.map((rule) => (
              <option key={rule} value={rule}>
                {t(`integrations.rules.${rule}`, { system })}
              </option>
            ))}
          </SelectField>
        )}
      </div>
      {remote && remote.choices.length > 0 && (incoming || outgoing) && (
        <div className="grid gap-4 sm:grid-cols-2">
          {incoming && (
            <ValueTable
              title={t("integrations.mapping.valuesIn", { system })}
              from={remote.choices}
              to={local.choices}
              pairs={mapping.to_local ?? {}}
              onChange={(to_local) => onChange({ ...mapping, to_local })}
            />
          )}
          {outgoing && (
            <ValueTable
              title={t("integrations.mapping.valuesOut", { system })}
              from={local.choices}
              to={remote.choices}
              pairs={mapping.to_remote ?? {}}
              onChange={(to_remote) => onChange({ ...mapping, to_remote })}
            />
          )}
        </div>
      )}
    </section>
  );
}
