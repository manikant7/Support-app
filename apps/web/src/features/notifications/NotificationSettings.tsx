import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api, unwrap, type Schemas } from "../../api";
import { Button, ErrorAlert, Loaded } from "../../components/ui";

type Channels = Schemas["Channels"];

const queryKey = ["notification-settings"];

function SettingsForm({ settings }: { settings: Channels[] }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (body: Channels[]) => unwrap(api.PUT("/api/v1/notification-settings", { body })),
    onSuccess: (saved) => client.setQueryData(queryKey, saved),
  });
  const columns = [
    { name: "in_app", label: t("notifications.settings.inApp") },
    { name: "email", label: t("notifications.settings.email") },
  ] as const;
  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        save.mutate(
          settings.map(({ kind }) => ({
            kind,
            in_app: form.has(`${kind}.in_app`),
            email: form.has(`${kind}.email`),
          })),
        );
      }}
    >
      <ErrorAlert error={save.error} />
      {save.isSuccess && (
        <p role="status" className="text-sm text-ok">
          {t("notifications.settings.saved")}
        </p>
      )}
      <table className="w-full text-sm">
        <thead>
          <tr className="text-xs text-muted">
            <td />
            {columns.map(({ name, label }) => (
              <th key={name} scope="col" className="px-2 pb-1 font-medium">
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {settings.map((item) => {
            const kind = t(`notifications.settings.kinds.${item.kind}`);
            return (
              <tr key={item.kind} className="border-t border-line">
                <th scope="row" className="py-2 text-left font-normal">
                  {kind}
                </th>
                {columns.map(({ name, label }) => (
                  <td key={name} className="text-center">
                    {/* Makes the area to tap larger. */}
                    <label className="inline-flex p-2">
                      <input
                        type="checkbox"
                        name={`${item.kind}.${name}`}
                        defaultChecked={item[name]}
                        aria-label={`${kind}: ${label}`}
                        className="size-4 accent-accent"
                      />
                    </label>
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
      <Button type="submit" disabled={save.isPending}>
        {t("common.save")}
      </Button>
    </form>
  );
}

/** How to hear of what. Customers only have one kind of notification. */
export function NotificationSettings() {
  const { t } = useTranslation();
  const settings = useQuery({
    queryKey,
    queryFn: () => unwrap(api.GET("/api/v1/notification-settings")),
  });
  return (
    <section aria-labelledby="notification-settings" className="space-y-4">
      <h2 id="notification-settings" className="font-semibold">
        {t("notifications.settings.title")}
      </h2>
      <Loaded query={settings}>{(data) => <SettingsForm settings={data} />}</Loaded>
    </section>
  );
}
