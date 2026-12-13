import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId } from "react";
import { useTranslation } from "react-i18next";
import { api, unwrap } from "../../api";
import { Button, ErrorAlert } from "../../components/ui";
import { integrationsKey, type Conflict } from "./queries";

/** A field that was changed on both sides, and a button for each of the two values. */
export function ConflictChoice({
  ticketKey,
  connection,
  conflict,
}: {
  ticketKey: string;
  connection: string;
  conflict: Conflict;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const id = useId();
  const choose = useMutation({
    mutationFn: (side: "local" | "remote") =>
      unwrap(
        api.POST("/api/v1/tickets/{key}/conflicts/{conflict_id}", {
          params: { path: { key: ticketKey, conflict_id: conflict.id } },
          body: { side, revision: conflict.revision },
        }),
      ),
    // Also after a refusal, to show the newer value.
    onSettled: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: ["ticket", ticketKey] }),
        client.invalidateQueries({ queryKey: integrationsKey }),
      ]),
  });
  const sides = [
    { side: "local", title: t("integrations.conflict.here"), value: conflict.local_text },
    { side: "remote", title: connection, value: conflict.remote_text },
  ] as const;

  return (
    <section
      aria-labelledby={id}
      className="space-y-3 rounded border border-warning bg-surface p-3 text-sm"
    >
      <h3 id={id} className="font-medium">
        {t("integrations.conflict.title", { field: conflict.label })}
      </h3>
      <ErrorAlert
        error={choose.error}
        messages={{
          404: t("integrations.conflict.gone"),
          409: t("integrations.conflict.changed"),
        }}
      />
      <div className="grid gap-3 sm:grid-cols-2">
        {sides.map(({ side, title, value }) => (
          <div key={side} className="min-w-0 space-y-2">
            <p className="text-xs text-muted">{title}</p>
            <p className="max-h-48 overflow-y-auto whitespace-pre-wrap wrap-anywhere">
              {value || <em>{t("integrations.conflict.empty")}</em>}
            </p>
            {conflict.choice === null && (
              <Button
                disabled={choose.isPending}
                aria-label={t("integrations.conflict.keepName", {
                  name: title,
                  field: conflict.label,
                })}
                onClick={() => choose.mutate(side)}
              >
                {t("integrations.conflict.keep")}
              </Button>
            )}
          </div>
        ))}
      </div>
      {conflict.choice !== null && (
        <p role="status" className="text-muted">
          {t("integrations.conflict.decided", {
            name: conflict.choice === "local" ? sides[0].title : connection,
          })}
        </p>
      )}
    </section>
  );
}
