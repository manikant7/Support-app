import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api, unwrap, type Schemas } from "../../api";
import { Time } from "../../components/Time";
import { Button, ErrorAlert } from "../../components/ui";
import { ConflictChoice } from "./ConflictChoice";
import { ticketLinksQuery } from "./queries";
import { RemoteTicketLink } from "./RemoteTicketLink";

type TicketLink = Schemas["TicketLinkOut"];

function LinkState({ link }: { link: TicketLink }) {
  const { t } = useTranslation();
  if (link.is_paused) return t("integrations.ticket.paused");
  if (link.is_waiting && link.problems.length === 0) return t("integrations.ticket.waiting");
  if (!link.last_synced_at) return null;
  return (
    <>
      {t("integrations.ticket.synced")} <Time value={link.last_synced_at} />
    </>
  );
}

function LinkPanel({ ticketKey, link }: { ticketKey: string; link: TicketLink }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const sync = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/tickets/{key}/links/{external_link_id}/sync", {
          params: { path: { key: ticketKey, external_link_id: link.id } },
        }),
      ),
    onSettled: () => client.invalidateQueries({ queryKey: ["ticket", ticketKey] }),
  });
  const system = t("integrations.ticket.system", {
    connector: link.connector,
    name: link.connection,
  });
  const problems = [...link.problems];
  if (link.review) problems.unshift(t(`integrations.review.${link.review}`));

  return (
    <li className="space-y-2">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
        <p className="mr-auto min-w-0 wrap-anywhere">
          {link.remote_key ? (
            <>
              {t("integrations.ticket.linked")}{" "}
              <RemoteTicketLink name={link.remote_key} url={link.remote_url} />{" "}
              {t("integrations.ticket.in", { system })}
            </>
          ) : (
            t("integrations.ticket.notYet", { system })
          )}
          {link.remote_requester && (
            <> · {t("integrations.ticket.requester", { name: link.remote_requester })}</>
          )}
        </p>
        <p role="status" className="text-xs text-muted">
          <LinkState link={link} />
        </p>
        <Button
          aria-label={t("integrations.ticket.syncName", { name: link.connection })}
          disabled={sync.isPending || link.is_paused || link.review === "duplicate"}
          onClick={() => sync.mutate()}
        >
          {t("integrations.ticket.sync")}
        </Button>
      </div>
      <ErrorAlert error={sync.error} messages={{ 409: t("integrations.ticket.ended") }} />
      {problems.length > 0 && (
        <ul className="list-disc pl-5 text-sm wrap-anywhere text-danger">
          {problems.map((problem) => (
            <li key={problem}>{problem}</li>
          ))}
        </ul>
      )}
      {link.conflicts.map((conflict) => (
        <ConflictChoice
          key={conflict.id}
          ticketKey={ticketKey}
          connection={link.connection}
          conflict={conflict}
        />
      ))}
    </li>
  );
}

/** Where the ticket also exists, and what stands in the way of keeping both the same. */
export function TicketLinks({ ticketKey }: { ticketKey: string }) {
  const { t } = useTranslation();
  const links = useQuery(ticketLinksQuery(ticketKey)).data ?? [];
  if (links.length === 0) return null;
  return (
    <section aria-label={t("integrations.ticket.title")}>
      <ul className="space-y-4 rounded border border-line bg-surface p-3">
        {links.map((link) => (
          <LinkPanel key={link.id} ticketKey={ticketKey} link={link} />
        ))}
      </ul>
    </section>
  );
}
