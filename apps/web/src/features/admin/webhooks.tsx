import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api, projectsQuery, unwrap, type Project, type Schemas } from "../../api";
import { DeleteDialog, FormDialog, List, ListPage, Row } from "../../components/lists";
import { Time } from "../../components/Time";
import {
  Button,
  CheckboxField,
  Dialog,
  ErrorAlert,
  Loaded,
  text,
  TextField,
} from "../../components/ui";

type Webhook = Schemas["WebhookOut"];
type Delivery = Schemas["DeliveryOut"];
type EventKind = Schemas["EventKind"];

/** A secret that is only shown this once. */
interface Shown {
  name: string;
  secret: string;
}

const eventKinds = [
  ["ticket.created", "automation.webhooks.events.ticketCreated"],
  ["ticket.changed", "automation.webhooks.events.ticketChanged"],
  ["comment.created", "automation.webhooks.events.commentCreated"],
  ["attachment.created", "automation.webhooks.events.attachmentCreated"],
] as const satisfies [EventKind, string][];
const webhooksKey = ["webhooks"];
const PAGE = 20;

const toggle = <T,>(list: T[], item: T, on: boolean) =>
  on ? [...list, item] : list.filter((other) => other !== item);

/** Adds a webhook, or edits `webhook`. */
function WebhookDialog({
  webhook,
  projects,
  onClose,
  onCreated,
}: {
  webhook?: Webhook;
  projects: Project[];
  onClose: () => void;
  onCreated: (shown: Shown) => void;
}) {
  const { t } = useTranslation();
  const [events, setEvents] = useState<EventKind[]>(
    webhook?.events ?? eventKinds.map(([kind]) => kind),
  );
  const [isLimited, setIsLimited] = useState((webhook?.projects.length ?? 0) > 0);
  const [chosen, setChosen] = useState(webhook?.projects ?? []);
  return (
    <FormDialog
      title={webhook ? t("admin.editName", { name: webhook.name }) : t("automation.webhooks.add")}
      refresh={webhooksKey}
      conflict={t("automation.webhooks.noKey")}
      invalid={t("automation.webhooks.badUrl")}
      // No projects at all would mean every project to the server.
      disabled={events.length === 0 || (isLimited && chosen.length === 0)}
      onClose={onClose}
      save={async (form) => {
        const body = {
          name: text(form, "name"),
          url: text(form, "url"),
          events,
          projects: isLimited ? chosen : [],
          include_internal: form.has("internal"),
          is_active: form.has("active"),
        };
        if (webhook) {
          await unwrap(
            api.PUT("/api/v1/webhooks/{webhook_id}", {
              params: { path: { webhook_id: webhook.id } },
              body,
            }),
          );
        } else {
          const { secret } = await unwrap(api.POST("/api/v1/webhooks", { body }));
          onCreated({ name: body.name, secret });
        }
      }}
    >
      <TextField
        label={t("common.name")}
        name="name"
        defaultValue={webhook?.name}
        maxLength={200}
        required
      />
      <TextField
        label={t("automation.webhooks.url")}
        hint={t("automation.webhooks.urlHint")}
        name="url"
        type="url"
        defaultValue={webhook?.url}
        maxLength={2000}
        required
      />
      <fieldset className="space-y-1.5">
        <legend className="mb-1 text-sm font-medium">{t("automation.webhooks.send")}</legend>
        {eventKinds.map(([kind, label]) => (
          <CheckboxField
            key={kind}
            label={t(label)}
            checked={events.includes(kind)}
            onChange={(event) => setEvents(toggle(events, kind, event.target.checked))}
          />
        ))}
      </fieldset>
      <CheckboxField
        label={t("automation.webhooks.internal")}
        hint={t("automation.webhooks.internalHint")}
        name="internal"
        defaultChecked={webhook?.include_internal ?? false}
      />
      <fieldset className="space-y-2">
        <legend className="mb-1 text-sm font-medium">{t("admin.projects")}</legend>
        {[false, true].map((option) => (
          <label key={String(option)} className="flex items-center gap-2 text-sm">
            <input
              type="radio"
              name="limited"
              className="accent-accent"
              checked={isLimited === option}
              onChange={() => setIsLimited(option)}
            />
            {t(option ? "admin.someProjects" : "admin.allProjects")}
          </label>
        ))}
        {isLimited && (
          <div className="ml-6 max-h-48 space-y-1.5 overflow-y-auto p-1">
            {projects.map(({ key, name }) => (
              <CheckboxField
                key={key}
                label={`${name} (${key})`}
                checked={chosen.includes(key)}
                onChange={(event) => setChosen(toggle(chosen, key, event.target.checked))}
              />
            ))}
          </div>
        )}
      </fieldset>
      <CheckboxField
        label={t("automation.webhooks.active")}
        name="active"
        defaultChecked={webhook?.is_active ?? true}
      />
    </FormDialog>
  );
}

function SecretDialog({ shown, onClose }: { shown: Shown; onClose: () => void }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  return (
    <Dialog title={t("automation.webhooks.secretOf", { name: shown.name })} onClose={onClose}>
      <div className="space-y-4">
        <p className="text-sm">{t("automation.webhooks.secretHint")}</p>
        <TextField
          label={t("automation.webhooks.secret")}
          value={shown.secret}
          readOnly
          onFocus={(event) => event.target.select()}
        />
        <div className="flex justify-end gap-2">
          {/* Browsers only allow copying on secure pages. Elsewhere, select the text. */}
          {window.isSecureContext && (
            <Button
              onClick={() =>
                void navigator.clipboard.writeText(shown.secret).then(() => setCopied(true))
              }
            >
              {t(copied ? "admin.copied" : "admin.copy")}
            </Button>
          )}
          <Button onClick={onClose}>{t("common.close")}</Button>
        </div>
      </div>
    </Dialog>
  );
}

/** Asks first, because the receiver refuses everything until it knows the new secret. */
function NewSecretDialog({
  webhook,
  onClose,
  onCreated,
}: {
  webhook: Webhook;
  onClose: () => void;
  onCreated: (shown: Shown) => void;
}) {
  const { t } = useTranslation();
  const replace = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/webhooks/{webhook_id}/secret", {
          params: { path: { webhook_id: webhook.id } },
        }),
      ),
    onSuccess: ({ secret }) => {
      onClose();
      onCreated({ name: webhook.name, secret });
    },
  });
  return (
    <Dialog title={t("automation.webhooks.newSecretOf", { name: webhook.name })} onClose={onClose}>
      <div className="space-y-4">
        <ErrorAlert error={replace.error} messages={{ 409: t("automation.webhooks.noKey") }} />
        <p className="text-sm">{t("automation.webhooks.newSecretHint")}</p>
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" disabled={replace.isPending} onClick={() => replace.mutate()}>
            {t("automation.webhooks.newSecret")}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

const stateColors: Record<Schemas["DeliveryState"], string> = {
  pending: "text-warning",
  delivered: "text-ok",
  failed: "text-danger",
};

function DeliveryItem({ delivery }: { delivery: Delivery }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const send = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/webhook-deliveries/{delivery_id}/send", {
          params: { path: { delivery_id: delivery.id } },
        }),
      ),
    onSettled: () => client.invalidateQueries({ queryKey: webhooksKey }),
  });
  const { state, error, attempts } = delivery;
  const wasTried = state === "pending" && attempts > 0;
  const facts = [
    attempts > 0 && t("automation.webhooks.attempts", { count: attempts }),
    delivery.status_code !== null &&
      t("automation.webhooks.status", { status: delivery.status_code }),
    delivery.duration_ms !== null &&
      t("automation.webhooks.duration", { count: delivery.duration_ms }),
  ].filter(Boolean);
  return (
    <li className="space-y-1 py-3 text-sm wrap-anywhere">
      <div className="flex items-start justify-between gap-2">
        <div>
          <p>
            <span className={`font-medium ${stateColors[state]}`}>
              {t(wasTried ? "automation.webhooks.retrying" : `automation.webhooks.states.${state}`)}
            </span>{" "}
            {delivery.event}
            {delivery.ticket_key && ` · ${delivery.ticket_key}`}
          </p>
          <p className="text-xs text-muted">
            <Time value={delivery.created_at} />
            {facts.length > 0 && ` · ${facts.join(" · ")}`}
          </p>
        </div>
        {state !== "pending" && (
          <Button
            aria-label={t("automation.webhooks.sendAgainName", {
              name: `${delivery.event} ${delivery.ticket_key ?? ""}`.trim(),
            })}
            disabled={send.isPending}
            onClick={() => send.mutate()}
          >
            {t("automation.webhooks.sendAgain")}
          </Button>
        )}
      </div>
      <ErrorAlert error={send.error} messages={{ 409: t("automation.webhooks.isOff") }} />
      {error && <p className="text-xs text-danger">{t(`automation.webhooks.errors.${error}`)}</p>}
      {wasTried && delivery.next_attempt_at && (
        <p className="text-xs">
          {t("automation.webhooks.nextAttempt")} <Time value={delivery.next_attempt_at} />
        </p>
      )}
      {delivery.detail && (
        <details className="text-xs">
          <summary className="cursor-pointer">{t("automation.webhooks.answer")}</summary>
          <pre className="mt-1 max-h-40 overflow-y-auto rounded bg-canvas p-2 whitespace-pre-wrap">
            {delivery.detail}
          </pre>
        </details>
      )}
    </li>
  );
}

function DeliveriesDialog({ webhook, onClose }: { webhook: Webhook; onClose: () => void }) {
  const { t } = useTranslation();
  const deliveries = useInfiniteQuery({
    queryKey: [...webhooksKey, webhook.id, "deliveries"],
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/webhooks/{webhook_id}/deliveries", {
          params: {
            path: { webhook_id: webhook.id },
            query: { before: pageParam, limit: PAGE },
          },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => (page.length < PAGE ? undefined : page.at(-1)?.id),
    staleTime: 0,
    // Until everything has been tried once.
    refetchInterval: ({ state }) =>
      state.data?.pages.flat().some((row) => row.state === "pending" && row.attempts === 0)
        ? 2000
        : false,
  });
  return (
    <Dialog title={t("automation.webhooks.deliveriesOf", { name: webhook.name })} onClose={onClose}>
      <div className="space-y-4">
        <p className="text-sm text-muted">{t("automation.webhooks.deliveriesHint")}</p>
        <Loaded query={deliveries}>
          {({ pages }) => {
            const rows = pages.flat();
            return rows.length === 0 ? (
              <p className="text-sm">{t("automation.webhooks.noDeliveries")}</p>
            ) : (
              <ul className="divide-y divide-line">
                {rows.map((delivery) => (
                  <DeliveryItem key={delivery.id} delivery={delivery} />
                ))}
              </ul>
            );
          }}
        </Loaded>
        <div className="flex justify-between gap-2">
          {deliveries.hasNextPage && (
            <Button
              disabled={deliveries.isFetchingNextPage}
              onClick={() => void deliveries.fetchNextPage()}
            >
              {t("inbox.more")}
            </Button>
          )}
          <Button className="ml-auto" onClick={onClose}>
            {t("common.close")}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

function Health({ webhook }: { webhook: Webhook }) {
  const { t } = useTranslation();
  if (!webhook.is_active) {
    const { disabled_reason: reason } = webhook;
    return (
      <span className={`block font-semibold ${reason ? "text-danger" : ""}`}>
        {t(reason ? `automation.webhooks.disabled.${reason}` : "automation.off")}
      </span>
    );
  }
  return (
    webhook.failing_since && (
      <span className="block font-semibold text-danger">
        {t("automation.webhooks.failingSince")} <Time value={webhook.failing_since} />
      </span>
    )
  );
}

type Open = { kind: "edit" | "secret" | "deliveries" | "delete"; webhook: Webhook } | "new" | null;

export function WebhooksPage() {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [open, setOpen] = useState<Open>(null);
  const [shown, setShown] = useState<Shown | null>(null);
  const projects = useQuery(projectsQuery);
  const webhooks = useQuery({
    queryKey: webhooksKey,
    queryFn: () => unwrap(api.GET("/api/v1/webhooks")),
  });
  const test = useMutation({
    mutationFn: (webhook: Webhook) =>
      unwrap(
        api.POST("/api/v1/webhooks/{webhook_id}/test", {
          params: { path: { webhook_id: webhook.id } },
        }),
      ),
    // They show what comes of it.
    onSuccess: (_, webhook) => setOpen({ kind: "deliveries", webhook }),
  });
  const close = () => {
    setOpen(null);
    // Deliveries that were watched may have changed the state of the webhook.
    void client.invalidateQueries({ queryKey: webhooksKey, exact: true });
  };
  const webhook = open && open !== "new" ? open.webhook : undefined;
  const kind = open && open !== "new" ? open.kind : open;
  return (
    <ListPage
      title={t("automation.webhooks.title")}
      hint={t("automation.webhooks.hint")}
      add={t("automation.webhooks.add")}
      onAdd={() => setOpen("new")}
    >
      <ErrorAlert error={test.error ?? projects.error} />
      <Loaded query={webhooks}>
        {(data) => (
          <List items={data}>
            {(row) => {
              const { name } = row;
              return (
                <Row
                  key={row.id}
                  title={name}
                  detail={
                    <>
                      {row.url}
                      {row.projects.length > 0 && ` · ${row.projects.join(", ")}`}
                      {row.include_internal && ` · ${t("automation.webhooks.withInternal")}`}
                      <Health webhook={row} />
                    </>
                  }
                  actions={
                    <div className="flex flex-wrap gap-2">
                      <Button
                        aria-label={t("automation.webhooks.testName", { name })}
                        disabled={test.isPending}
                        onClick={() => test.mutate(row)}
                      >
                        {t("automation.webhooks.test")}
                      </Button>
                      <Button
                        aria-label={t("automation.webhooks.deliveriesOf", { name })}
                        onClick={() => setOpen({ kind: "deliveries", webhook: row })}
                      >
                        {t("automation.webhooks.deliveries")}
                      </Button>
                      <Button
                        aria-label={t("automation.webhooks.newSecretOf", { name })}
                        onClick={() => setOpen({ kind: "secret", webhook: row })}
                      >
                        {t("automation.webhooks.newSecret")}
                      </Button>
                      <Button
                        aria-label={t("admin.editName", { name })}
                        onClick={() => setOpen({ kind: "edit", webhook: row })}
                      >
                        {t("common.edit")}
                      </Button>
                      <Button
                        aria-label={t("common.deleteName", { name })}
                        onClick={() => setOpen({ kind: "delete", webhook: row })}
                      >
                        {t("common.delete")}
                      </Button>
                    </div>
                  }
                />
              );
            }}
          </List>
        )}
      </Loaded>
      {(kind === "new" || kind === "edit") && projects.data && (
        <WebhookDialog
          webhook={webhook}
          projects={projects.data}
          onClose={close}
          onCreated={setShown}
        />
      )}
      {webhook && kind === "secret" && (
        <NewSecretDialog webhook={webhook} onClose={close} onCreated={setShown} />
      )}
      {webhook && kind === "deliveries" && <DeliveriesDialog webhook={webhook} onClose={close} />}
      {webhook && kind === "delete" && (
        <DeleteDialog
          name={webhook.name}
          refresh={webhooksKey}
          remove={() =>
            unwrap(
              api.DELETE("/api/v1/webhooks/{webhook_id}", {
                params: { path: { webhook_id: webhook.id } },
              }),
            )
          }
          onClose={close}
        />
      )}
      {shown && <SecretDialog shown={shown} onClose={() => setShown(null)} />}
    </ListPage>
  );
}
