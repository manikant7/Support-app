import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api, unwrap } from "../../api";
import { Dialog, FormActions, Loaded, SelectField, text, TextField } from "../../components/ui";
import { ConfigFields } from "./ConfigFields";
import { clearedSecrets, readConfig, readFields } from "./configSchema";
import { connectorsQuery, integrationsKey, type Connection, type Connector } from "./queries";
import { ServerProblem } from "./ServerProblem";

function ConnectionForm({
  connectors,
  connection,
  onSaved,
  onClose,
}: {
  connectors: Connector[];
  connection?: Connection;
  onSaved: (saved: Connection) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [kind, setKind] = useState(connection?.kind ?? connectors[0]?.kind ?? "");
  const connector = connectors.find((item) => item.kind === kind);
  const fields = connector ? readFields(connector) : [];
  const mutation = useMutation({
    mutationFn: (form: FormData) => {
      const name = text(form, "name");
      const config = readConfig(form, fields);
      return connection
        ? unwrap(
            api.PATCH("/api/v1/integrations/connections/{connection_id}", {
              params: { path: { connection_id: connection.id } },
              body: { name, config, clear_secrets: clearedSecrets(form, fields) },
            }),
          )
        : unwrap(api.POST("/api/v1/integrations/connections", { body: { kind, name, config } }));
    },
    onSuccess: async (saved) => {
      await client.invalidateQueries({ queryKey: integrationsKey });
      onSaved(saved);
    },
  });

  if (connectors.length === 0) return <p>{t("integrations.noConnectors")}</p>;
  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        mutation.mutate(new FormData(event.currentTarget));
      }}
    >
      {!connection && (
        <SelectField
          label={t("integrations.system")}
          value={kind}
          onChange={(event) => setKind(event.target.value)}
        >
          {connectors.map((item) => (
            <option key={item.kind} value={item.kind}>
              {item.name}
            </option>
          ))}
        </SelectField>
      )}
      <TextField
        label={t("common.name")}
        hint={t("integrations.nameHint")}
        name="name"
        defaultValue={connection?.name}
        maxLength={200}
        required
      />
      {/* The key starts again with the defaults of another system. */}
      <div key={kind} className="space-y-4">
        <ConfigFields fields={fields} connection={connection} />
      </div>
      <ServerProblem error={mutation.error} />
      <FormActions pending={mutation.isPending || !connector} onCancel={onClose} />
    </form>
  );
}

export function ConnectionDialog({
  connection,
  onSaved,
  onClose,
}: {
  connection?: Connection;
  onSaved: (saved: Connection) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const connectors = useQuery(connectorsQuery);
  return (
    <Dialog
      title={
        connection
          ? t("admin.editName", { name: connection.name })
          : t("integrations.addConnection")
      }
      onClose={onClose}
    >
      <Loaded query={connectors}>
        {(data) => (
          <ConnectionForm
            connectors={data}
            connection={connection}
            onSaved={onSaved}
            onClose={onClose}
          />
        )}
      </Loaded>
    </Dialog>
  );
}
