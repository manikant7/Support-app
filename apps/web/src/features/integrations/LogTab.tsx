import { infiniteQueryOptions, useInfiniteQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api, unwrap, type Schemas } from "../../api";
import { Time } from "../../components/Time";
import { Button, Loaded, SelectField, TextField } from "../../components/ui";
import { integrationsKey, type Connection } from "./queries";

type Level = Schemas["LogLevel"];
const levels: Level[] = ["info", "warning", "error"];
const colors: Record<Level, string> = { info: "text-muted", warning: "text-warning", error: "text-danger" }; // prettier-ignore

const logQuery = (connectionId: string, level: Level | "", key: string) =>
  infiniteQueryOptions({
    queryKey: [...integrationsKey, "log", connectionId, level, key],
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/integrations/log", {
          params: {
            query: {
              connection_id: connectionId,
              level: level || undefined,
              key,
              cursor: pageParam,
            },
          },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor,
    placeholderData: (previous) => previous,
  });

/** What has happened in the last 30 days. */
export function LogTab({ connection }: { connection: Connection }) {
  const { t } = useTranslation();
  const [level, setLevel] = useState<Level | "">("");
  const [key, setKey] = useState("");
  const log = useInfiniteQuery(logQuery(connection.id, level, key.trim()));
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <SelectField
          label={t("integrations.log.level")}
          value={level}
          onChange={(event) => setLevel(event.target.value as Level | "")}
        >
          <option value="">{t("integrations.log.all")}</option>
          {levels.map((item) => (
            <option key={item} value={item}>
              {t(`integrations.log.levels.${item}`)}
            </option>
          ))}
        </SelectField>
        <TextField
          label={t("integrations.log.ticket")}
          hint={t("integrations.log.ticketHint")}
          type="search"
          value={key}
          maxLength={200}
          onChange={(event) => setKey(event.target.value)}
        />
      </div>
      <Loaded query={log}>
        {({ pages }) => {
          const items = pages.flatMap((page) => page.items);
          if (items.length === 0) {
            return <p className="text-muted">{t("integrations.log.empty")}</p>;
          }
          return (
            <ul className="divide-y divide-line rounded border border-line bg-surface text-sm">
              {items.map((item) => (
                <li key={item.id} className="px-4 py-2">
                  <p className="text-xs text-muted">
                    <Time value={item.created_at} />
                    {" · "}
                    <span className={colors[item.level]}>
                      {t(`integrations.log.levels.${item.level}`)}
                    </span>
                    {[item.ticket_key, item.remote_key].filter(Boolean).map((name) => ` · ${name}`)}
                  </p>
                  <p className="wrap-anywhere">{item.message}</p>
                </li>
              ))}
            </ul>
          );
        }}
      </Loaded>
      {log.hasNextPage && (
        <Button disabled={log.isFetching} onClick={() => void log.fetchNextPage()}>
          {t("integrations.log.more")}
        </Button>
      )}
    </div>
  );
}
