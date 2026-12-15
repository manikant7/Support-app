import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api, unwrap } from "../../api";
import { Alert, Button, SelectField } from "../../components/ui";
import { MappingRow } from "./MappingRow";
import { fittingFields, mapTo, withoutOldValues } from "./mappingRules";
import { integrationsKey, type Mapping, type MappingInfo, type ProjectLink } from "./queries";
import { ServerProblem } from "./ServerProblem";
import { useFieldName } from "./useFieldName";

/** Which fields belong together. Begins with suggestions if nothing has been chosen yet. */
export function MappingEditor({
  link,
  info,
  system,
}: {
  link: ProjectLink;
  info: MappingInfo;
  /** The name of the connection. */
  system: string;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const fieldName = useFieldName();
  const isNew = info.mappings.length === 0;
  const [mappings, setMappings] = useState<Mapping[]>(isNew ? info.suggestions : info.mappings);
  const [isEdited, setIsEdited] = useState(false);
  const save = useMutation({
    mutationFn: () =>
      unwrap(
        api.PUT("/api/v1/integrations/links/{link_id}/mapping", {
          params: { path: { link_id: link.id } },
          body: { mappings: mappings.map((mapping) => withoutOldValues(mapping, info)) },
        }),
      ),
    onSuccess: async () => {
      setIsEdited(false);
      await client.invalidateQueries({ queryKey: integrationsKey });
    },
  });
  const change = (next: Mapping[]) => {
    setMappings(next);
    setIsEdited(true);
    save.reset();
  };

  const unused = info.local_fields.filter(
    (field) =>
      !mappings.some((mapping) => mapping.local_field === field.id) &&
      fittingFields(field, mappings, info.remote_fields).length > 0,
  );
  const add = (id: string) => {
    const local = unused.find((field) => field.id === id);
    if (!local) return;
    const free = fittingFields(local, mappings, info.remote_fields);
    const suggested = info.suggestions.find((item) => item.local_field === id);
    const remote = free.find((field) => field.id === suggested?.remote_field) ?? free[0];
    if (remote) change([...mappings, mapTo(local, remote)]);
  };

  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <p className="text-sm text-muted">{t("integrations.mapping.hint", { system })}</p>
      {info.problem && <Alert>{t("integrations.unreachable", { text: info.problem })}</Alert>}
      {isNew && mappings.length > 0 && !save.isSuccess && (
        <p className="rounded border border-warning p-2 text-sm">
          {t("integrations.mapping.suggested")}
        </p>
      )}
      {mappings.length === 0 && <p className="text-muted">{t("integrations.mapping.none")}</p>}
      {mappings.map((mapping) => {
        const local = info.local_fields.find((field) => field.id === mapping.local_field);
        return (
          local && (
            <MappingRow
              key={local.id}
              name={fieldName(local.id, local.name)}
              local={local}
              mapping={mapping}
              mappings={mappings}
              remoteFields={info.remote_fields}
              direction={link.direction}
              system={system}
              onChange={(next) =>
                change(mappings.map((other) => (other === mapping ? next : other)))
              }
              onRemove={() => change(mappings.filter((other) => other !== mapping))}
            />
          )
        );
      })}
      {unused.length > 0 && (
        // Always shows its first option, and adds the one that is chosen.
        <SelectField
          label={t("integrations.mapping.add")}
          value=""
          onChange={(event) => add(event.target.value)}
        >
          <option value="">{t("common.choose")}</option>
          {unused.map((field) => (
            <option key={field.id} value={field.id}>
              {fieldName(field.id, field.name)}
            </option>
          ))}
        </SelectField>
      )}
      <ServerProblem error={save.error} />
      <div className="flex items-center gap-3">
        <Button type="submit" variant="primary" disabled={save.isPending}>
          {t("integrations.mapping.save")}
        </Button>
        <p role="status" className={`text-sm ${isEdited ? "text-warning" : "text-ok"}`}>
          {isEdited ? t("integrations.mapping.unsaved") : save.isSuccess && t("settings.saved")}
        </p>
      </div>
    </form>
  );
}
