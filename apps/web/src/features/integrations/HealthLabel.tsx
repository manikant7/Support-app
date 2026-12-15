import { useTranslation } from "react-i18next";
import type { Connection } from "./queries";

const colors: Record<Connection["health"], string> = {
  unused: "text-muted",
  ok: "text-ok",
  degraded: "text-danger",
  limited: "text-warning",
  paused: "text-warning",
};

/** How a connection is doing. */
export function HealthLabel({ connection }: { connection: Connection }) {
  const { t } = useTranslation();
  const needsHelp = connection.pause_reason === "authentication";
  return (
    <span
      className={`inline-block rounded-full border px-2 py-0.5 text-xs ${
        needsHelp ? "text-danger" : colors[connection.health]
      }`}
    >
      {needsHelp ? t("integrations.health.refused") : t(`integrations.health.${connection.health}`)}
    </span>
  );
}
