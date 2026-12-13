import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api, unwrap } from "../../api";
import { Button, CheckboxField, SelectField, text, TextField } from "../../components/ui";
import {
  connectorsQuery,
  directions,
  integrationsKey,
  type Connection,
  type Direction,
  type ProjectLink,
} from "./queries";
import { ServerProblem } from "./ServerProblem";

/** What is copied, and which way. */
export function LinkSettings({ link, connection }: { link: ProjectLink; connection: Connection }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const connectors = useQuery(connectorsQuery).data;
  const connector = connectors?.find((item) => item.kind === connection.kind);
  const [direction, setDirection] = useState<Direction>(link.direction);
  const save = useMutation({
    mutationFn: (form: FormData) =>
      unwrap(
        api.PATCH("/api/v1/integrations/links/{link_id}", {
          params: { path: { link_id: link.id } },
          body: {
            direction,
            sync_comments: form.has("comments"),
            poll_minutes: Number(text(form, "minutes")),
            ...(connector?.attachments && { sync_attachments: form.has("files") }),
            ...(connector?.internal_comments && { send_internal: form.has("internal") }),
          },
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: integrationsKey }),
  });
  const system = connection.name;
  return (
    <form
      className="space-y-4"
      onChange={() => save.reset()}
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate(new FormData(event.currentTarget));
      }}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        <SelectField
          label={t("integrations.link.direction")}
          hint={t(`integrations.directionHints.${direction}`, { system })}
          value={direction}
          onChange={(event) => setDirection(event.target.value as Direction)}
        >
          {directions.map((item) => (
            <option key={item} value={item}>
              {t(`integrations.directions.${item}`)}
            </option>
          ))}
        </SelectField>
        <TextField
          label={t("integrations.link.minutes")}
          hint={t("integrations.link.minutesHint")}
          name="minutes"
          type="number"
          min={1}
          max={1440}
          defaultValue={link.poll_minutes}
          required
        />
      </div>
      <CheckboxField
        label={t("integrations.link.comments")}
        hint={t("integrations.link.commentsHint")}
        name="comments"
        defaultChecked={link.sync_comments}
      />
      {connector?.attachments && (
        <CheckboxField
          label={t("integrations.link.files")}
          hint={t("integrations.link.filesHint")}
          name="files"
          defaultChecked={link.sync_attachments}
        />
      )}
      {connector?.internal_comments && direction !== "in" && (
        <CheckboxField
          label={t("integrations.link.internal", { system })}
          hint={t("integrations.link.internalHint", { system })}
          name="internal"
          defaultChecked={link.send_internal}
        />
      )}
      <ServerProblem error={save.error} />
      <div className="flex items-center gap-3">
        <Button type="submit" variant="primary" disabled={save.isPending || !connector}>
          {t("common.save")}
        </Button>
        <p role="status" className="text-sm text-ok">
          {save.isSuccess && t("settings.saved")}
        </p>
      </div>
    </form>
  );
}
