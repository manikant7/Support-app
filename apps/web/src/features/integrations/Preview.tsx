import { useMutation } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api, unwrap, type Schemas } from "../../api";
import { Alert, Button, ErrorAlert } from "../../components/ui";
import type { ProjectLink } from "./queries";
import { RemoteTicketLink } from "./RemoteTicketLink";
import { useFieldName } from "./useFieldName";

type PreviewData = Schemas["PreviewOut"];

function Warnings({ preview, system }: { preview: PreviewData; system: string }) {
  const { t } = useTranslation();
  const fieldName = useFieldName();
  const texts = [];
  if (preview.missing_required.length > 0) {
    const fields = preview.missing_required.join(", ");
    texts.push(t("integrations.preview.missing", { system, fields }));
  }
  for (const { field, name, to_local, to_remote } of preview.unmapped) {
    const values = { system, field: fieldName(field, name) };
    if (to_local.length > 0) {
      const names = to_local.join(", ");
      texts.push(t("integrations.preview.unmappedIn", { ...values, names }));
    }
    if (to_remote.length > 0) {
      const names = to_remote.join(", ");
      texts.push(t("integrations.preview.unmappedOut", { ...values, names }));
    }
  }
  if (texts.length === 0) return null;
  return (
    <ul className="list-disc space-y-1 rounded border border-warning py-2 pr-3 pl-7 text-sm">
      {texts.map((text) => (
        <li key={text} className="wrap-anywhere">
          {text}
        </li>
      ))}
    </ul>
  );
}

function Example({ example }: { example: PreviewData["examples"][number] }) {
  const { t } = useTranslation();
  const fieldName = useFieldName();
  return (
    <li className="space-y-2 rounded border border-line bg-surface p-3 text-sm">
      <p>
        <RemoteTicketLink name={example.remote_key} url={example.remote_url} />
      </p>
      <dl className="space-y-1">
        {example.values.map(({ field, name, value }) => (
          <div key={field} className="grid gap-x-4 sm:grid-cols-[9rem_minmax(0,1fr)]">
            <dt className="text-muted">{fieldName(field, name)}</dt>
            <dd className="whitespace-pre-wrap wrap-anywhere">{value || t("common.none")}</dd>
          </div>
        ))}
      </dl>
      {example.problems.length > 0 && (
        <ul className="list-disc pl-5 wrap-anywhere text-warning">
          {example.problems.map((problem) => (
            <li key={problem}>{problem}</li>
          ))}
        </ul>
      )}
    </li>
  );
}

/** What the link would do, before it does anything. */
export function Preview({ link, system }: { link: ProjectLink; system: string }) {
  const { t } = useTranslation();
  const preview = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/integrations/links/{link_id}/preview", {
          params: { path: { link_id: link.id } },
        }),
      ),
  });
  const data = preview.data;
  return (
    <div className="space-y-4">
      <p className="text-sm text-muted">{t("integrations.preview.hint")}</p>
      <Button disabled={preview.isPending} onClick={() => preview.mutate()}>
        {t("integrations.preview.show")}
      </Button>
      <p role="status" className="text-sm">
        {preview.isPending && t("common.loading")}
        {data &&
          !data.problem &&
          t(data.is_more ? "integrations.preview.foundMore" : "integrations.preview.found", {
            count: data.found,
            system,
          })}
      </p>
      <ErrorAlert error={preview.error} />
      {data?.problem && <Alert>{t("integrations.unreachable", { text: data.problem })}</Alert>}
      {data && <Warnings preview={data} system={system} />}
      {data && data.examples.length > 0 && (
        <>
          <h3 className="text-sm font-medium">{t("integrations.preview.examples")}</h3>
          <ul className="space-y-3">
            {data.examples.map((example) => (
              <Example key={example.remote_key} example={example} />
            ))}
          </ul>
        </>
      )}
    </div>
  );
}
