import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Markdown } from "../../components/Markdown";
import { Button, control, Field, Loaded } from "../../components/ui";
import { connectorsQuery, type Connection } from "./queries";

/** How the other system can report changes at once. */
export function WebhookTab({ connection }: { connection: Connection }) {
  const { t } = useTranslation();
  const connectors = useQuery(connectorsQuery);
  const [copied, setCopied] = useState(false);
  const url = connection.webhook_url ?? "";
  return (
    <div className="space-y-4">
      <p className="text-sm text-muted">{t("integrations.webhook.hint")}</p>
      <div className="flex flex-wrap items-end gap-2">
        <div className="min-w-0 grow">
          <Field label={t("integrations.webhook.address")}>
            {(ids) => (
              <input
                {...ids}
                readOnly
                value={url}
                className={control}
                onFocus={(event) => event.target.select()}
              />
            )}
          </Field>
        </div>
        {/* Browsers only allow this on secure sites. */}
        {window.isSecureContext && (
          <Button
            onClick={() => void navigator.clipboard.writeText(url).then(() => setCopied(true))}
          >
            {t("integrations.webhook.copy")}
          </Button>
        )}
        <span role="status" className="text-sm text-ok">
          {copied && t("integrations.webhook.copied")}
        </span>
      </div>
      <Loaded query={connectors}>
        {(data) => (
          <Markdown>
            {data.find((item) => item.kind === connection.kind)?.webhook_help ?? ""}
          </Markdown>
        )}
      </Loaded>
    </div>
  );
}
