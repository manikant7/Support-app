import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api, unwrap } from "../../api";
import { Button } from "../../components/ui";
import { importModes, integrationsKey, type ImportMode, type ProjectLink } from "./queries";
import { ServerProblem } from "./ServerProblem";

/** Ends the draft: from now on, tickets are copied. */
export function StartForm({ link, system }: { link: ProjectLink; system: string }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [mode, setMode] = useState<ImportMode>("new");
  const start = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/integrations/links/{link_id}/start", {
          params: { path: { link_id: link.id } },
          body: { import_mode: mode },
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: integrationsKey }),
  });
  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        start.mutate();
      }}
    >
      {link.direction !== "out" && (
        <fieldset className="space-y-2">
          <legend className="mb-1 text-sm font-medium">
            {t("integrations.start.which", { system })}
          </legend>
          {importModes.map((item) => (
            <label key={item} className="flex items-center gap-2 text-sm">
              <input
                type="radio"
                name="mode"
                className="size-4 accent-accent"
                checked={mode === item}
                onChange={() => setMode(item)}
              />
              {t(`integrations.start.modes.${item}`)}
            </label>
          ))}
          <p className="text-xs text-muted">{t("integrations.start.importHint")}</p>
        </fieldset>
      )}
      {link.direction !== "in" && (
        <p className="rounded border border-warning p-2 text-sm">
          {t("integrations.start.outgoing", { system, project: link.project.name })}
        </p>
      )}
      <ServerProblem error={start.error} />
      <Button type="submit" variant="primary" disabled={start.isPending}>
        {t("integrations.start.submit")}
      </Button>
    </form>
  );
}
