import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api, unwrap } from "../../api";
import { Button, ErrorAlert } from "../../components/ui";

/** Only for staff. */
export function FollowButton({ ticketKey: key }: { ticketKey: string }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  // Below the ticket's key, because writing a comment also means following.
  const queryKey = ["ticket", key, "following"];
  const params = { path: { key } };
  const following = useQuery({
    queryKey,
    queryFn: () => unwrap(api.GET("/api/v1/tickets/{key}/following", { params })),
  }).data?.following;
  const change = useMutation({
    mutationFn: (next: boolean) =>
      unwrap(api.PUT("/api/v1/tickets/{key}/following", { params, body: { following: next } })),
    onSuccess: (answer) => client.setQueryData(queryKey, answer),
  });
  return (
    <div className="space-y-2">
      <ErrorAlert error={change.error} />
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <Button
          disabled={following === undefined || change.isPending}
          onClick={() => change.mutate(!following)}
        >
          {t(following ? "notifications.unfollow" : "notifications.follow")}
        </Button>
        <span className="text-xs text-muted">{t("notifications.followHint")}</span>
      </div>
    </div>
  );
}
