import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api, meQuery, projectsQuery, unwrap, type Schemas } from "../../api";
import { DeleteDialog, FormDialog, List, ListPage, Row } from "../../components/lists";
import { findUnknownPlaceholder, usePlaceholderHint } from "../../components/placeholders";
import {
  Alert,
  Button,
  Loaded,
  SelectField,
  text,
  TextAreaField,
  TextField,
} from "../../components/ui";

type Reply = Schemas["CannedReplyOut"];

// The projects are keys, which are never written like these.
const ONLY_ME = "me";
const EVERYWHERE = "all";
const repliesKey = ["canned-replies"];
const more = ["me.name"];

function ReplyDialog({ reply, onClose }: { reply?: Reply; onClose: () => void }) {
  const { t } = useTranslation();
  const me = useQuery(meQuery).data;
  const projects = useQuery(projectsQuery);
  const placeholderHint = usePlaceholderHint(more);
  const [body, setBody] = useState(reply?.body ?? "");
  const unknown = findUnknownPlaceholder(body, more);
  const canShare = me?.role === "manager" || me?.role === "admin";
  return (
    <FormDialog
      title={reply ? t("admin.editName", { name: reply.title }) : t("automation.replies.add")}
      refresh={repliesKey}
      disabled={unknown !== null || (canShare && !projects.data)}
      onClose={onClose}
      save={(form) => {
        const scope = canShare ? text(form, "scope") : ONLY_ME;
        const data = {
          title: text(form, "title"),
          body,
          is_personal: scope === ONLY_ME,
          project: scope === ONLY_ME || scope === EVERYWHERE ? null : scope,
        };
        if (!reply) return unwrap(api.POST("/api/v1/canned-replies", { body: data }));
        return unwrap(
          api.PUT("/api/v1/canned-replies/{reply_id}", {
            params: { path: { reply_id: reply.id } },
            body: data,
          }),
        );
      }}
    >
      <TextField
        label={t("ticket.title")}
        name="title"
        defaultValue={reply?.title}
        maxLength={200}
        required
      />
      <TextAreaField
        label={t("automation.text")}
        hint={placeholderHint}
        value={body}
        rows={8}
        maxLength={10_000}
        required
        onChange={(event) => setBody(event.target.value)}
      />
      {unknown && <Alert>{t("automation.unknownPlaceholder", { name: unknown })}</Alert>}
      {canShare && (
        <SelectField
          // The choice can only be shown once the projects are loaded.
          key={projects.status}
          label={t("automation.replies.scope")}
          name="scope"
          defaultValue={!reply || reply.is_personal ? ONLY_ME : (reply.project ?? EVERYWHERE)}
        >
          <option value={ONLY_ME}>{t("automation.replies.onlyMe")}</option>
          {me.all_projects && (
            <option value={EVERYWHERE}>{t("automation.replies.everywhere")}</option>
          )}
          {projects.data?.map((project) => (
            <option key={project.key} value={project.key}>
              {t("automation.replies.inProject", { name: project.name })}
            </option>
          ))}
        </SelectField>
      )}
    </FormDialog>
  );
}

export function RepliesPage() {
  const { t } = useTranslation();
  const [editing, setEditing] = useState<Reply | "new" | null>(null);
  const [deleting, setDeleting] = useState<Reply | null>(null);
  const projects = useQuery(projectsQuery).data;
  const replies = useQuery({
    queryKey: repliesKey,
    queryFn: () => unwrap(api.GET("/api/v1/canned-replies")),
  });
  const describeScope = (reply: Reply) => {
    if (reply.is_personal) return t("automation.replies.onlyMe");
    if (!reply.project) return t("automation.replies.everywhere");
    const project = projects?.find(({ key }) => key === reply.project);
    return t("automation.replies.inProject", { name: project?.name ?? reply.project });
  };
  return (
    <ListPage
      title={t("automation.replies.title")}
      hint={t("automation.replies.hint")}
      add={t("automation.replies.add")}
      onAdd={() => setEditing("new")}
    >
      <Loaded query={replies}>
        {(data) => (
          <List items={data}>
            {(reply) => (
              <Row
                key={reply.id}
                title={reply.title}
                detail={describeScope(reply)}
                actions={
                  reply.can_edit && (
                    <>
                      <Button
                        aria-label={t("admin.editName", { name: reply.title })}
                        onClick={() => setEditing(reply)}
                      >
                        {t("common.edit")}
                      </Button>
                      <Button
                        aria-label={t("common.deleteName", { name: reply.title })}
                        onClick={() => setDeleting(reply)}
                      >
                        {t("common.delete")}
                      </Button>
                    </>
                  )
                }
              />
            )}
          </List>
        )}
      </Loaded>
      {editing && (
        <ReplyDialog
          reply={editing === "new" ? undefined : editing}
          onClose={() => setEditing(null)}
        />
      )}
      {deleting && (
        <DeleteDialog
          name={deleting.title}
          refresh={repliesKey}
          remove={() =>
            unwrap(
              api.DELETE("/api/v1/canned-replies/{reply_id}", {
                params: { path: { reply_id: deleting.id } },
              }),
            )
          }
          onClose={() => setDeleting(null)}
        />
      )}
    </ListPage>
  );
}
