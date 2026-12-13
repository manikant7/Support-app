import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api, projectsQuery, unwrap, type Schemas } from "../../api";
import { DeleteDialog, FormDialog, List, ListPage, Row } from "../../components/lists";
import { Time } from "../../components/Time";
import {
  Button,
  CheckboxField,
  ErrorAlert,
  Loaded,
  SelectField,
  text,
  TextAreaField,
  TextField,
} from "../../components/ui";

type Mailbox = Schemas["MailboxOut"];
type SignIn = Schemas["SignIn"];
type Tls = Schemas["Tls"];

/** The start of the keys of everything here, so that one change refreshes all of it. */
const emailKey = ["email"];
const signIns: SignIn[] = ["none", "password", "microsoft", "google"];
const encryptions: Tls[] = ["starttls", "tls", "none"];

function ServerFields({
  protocol,
  server,
  hint,
  onHostChange,
}: {
  protocol: "smtp" | "imap";
  server: { host: string; port: number; tls: Tls };
  hint?: string;
  onHostChange?: (host: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <>
      <TextField
        label={t("email.host")}
        hint={hint}
        name={`${protocol}_host`}
        defaultValue={server.host}
        maxLength={253}
        autoComplete="off"
        required={protocol === "smtp"}
        onChange={(event) => onHostChange?.(event.target.value.trim())}
      />
      <div className="grid grid-cols-2 gap-3">
        <TextField
          label={t("email.port")}
          name={`${protocol}_port`}
          type="number"
          min={1}
          max={65535}
          defaultValue={server.port}
          required
        />
        <SelectField
          label={t("email.encryption")}
          name={`${protocol}_tls`}
          defaultValue={server.tls}
        >
          {encryptions.map((tls) => (
            <option key={tls} value={tls}>
              {t(`email.tls.${tls}`)}
            </option>
          ))}
        </SelectField>
      </div>
    </>
  );
}

const group = "space-y-3 border-t border-line pt-3";
const groupTitle = "float-left mb-3 w-full text-sm font-semibold";

function MailboxDialog({ mailbox, onClose }: { mailbox?: Mailbox; onClose: () => void }) {
  const { t } = useTranslation();
  const projects = useQuery(projectsQuery);
  const [signIn, setSignIn] = useState<SignIn>(mailbox?.sign_in ?? "password");
  const [receives, setReceives] = useState(Boolean(mailbox?.imap_host));
  const secret = {
    name: "secret",
    // Kept if it stays empty, but not when another kind is needed.
    required: !(mailbox?.has_secret && mailbox.sign_in === signIn),
    hint: mailbox?.has_secret ? t("email.secretKept") : undefined,
    autoComplete: "new-password",
  };
  return (
    <FormDialog
      title={mailbox ? t("admin.editName", { name: mailbox.address }) : t("email.add")}
      refresh={emailKey}
      conflict={t("email.conflict")}
      invalid={t("email.invalid")}
      disabled={!projects.data}
      onClose={onClose}
      save={async (form) => {
        const body: Schemas["MailboxIn"] = {
          address: text(form, "address"),
          name: text(form, "name"),
          is_default: mailbox?.is_default || form.has("is_default"),
          project: text(form, "project") || null,
          accept_unknown: form.has("accept_unknown"),
          staff_can_reply: form.has("staff_can_reply"),
          smtp_host: text(form, "smtp_host"),
          smtp_port: Number(text(form, "smtp_port")),
          smtp_tls: text(form, "smtp_tls") as Tls,
          imap_host: text(form, "imap_host"),
          imap_port: Number(text(form, "imap_port")),
          imap_tls: text(form, "imap_tls") as Tls,
          imap_folder: text(form, "imap_folder"),
          sign_in: signIn,
          username: text(form, "username"),
          tenant_id: text(form, "tenant_id"),
          client_id: text(form, "client_id"),
          secret: text(form, "secret") || null,
        };
        if (!mailbox) return unwrap(api.POST("/api/v1/email/mailboxes", { body }));
        return unwrap(
          api.PUT("/api/v1/email/mailboxes/{mailbox_id}", {
            params: { path: { mailbox_id: mailbox.id } },
            body,
          }),
        );
      }}
    >
      <ErrorAlert error={projects.error} />
      <TextField
        label={t("email.address")}
        name="address"
        type="email"
        defaultValue={mailbox?.address}
        maxLength={254}
        autoComplete="off"
        required
      />
      <TextField
        label={t("email.name")}
        hint={t("email.nameHint")}
        name="name"
        defaultValue={mailbox?.name}
        maxLength={200}
        required
      />
      {!mailbox?.is_default && (
        <CheckboxField label={t("email.default")} hint={t("email.defaultHint")} name="is_default" />
      )}

      <fieldset className={group}>
        <legend className={groupTitle}>{t("email.signIn")}</legend>
        <SelectField
          label={t("email.method")}
          hint={signIn === "none" ? undefined : t(`email.methodHints.${signIn}`)}
          value={signIn}
          onChange={(event) => setSignIn(event.target.value as SignIn)}
        >
          {signIns.map((method) => (
            <option key={method} value={method}>
              {t(`email.methods.${method}`)}
            </option>
          ))}
        </SelectField>
        {signIn !== "none" && (
          <TextField
            label={`${t("email.username")} (${t("common.optional")})`}
            hint={t("email.usernameHint")}
            name="username"
            defaultValue={mailbox?.username}
            maxLength={200}
            autoComplete="off"
          />
        )}
        {signIn === "microsoft" && (
          <>
            <TextField
              label={t("email.tenant")}
              name="tenant_id"
              defaultValue={mailbox?.tenant_id}
              required
            />
            <TextField
              label={t("email.client")}
              name="client_id"
              defaultValue={mailbox?.client_id}
              required
            />
          </>
        )}
        {signIn === "google" ? (
          <TextAreaField key="key" label={t("email.serviceKey")} rows={3} {...secret} />
        ) : (
          signIn !== "none" && (
            <TextField
              key={signIn}
              label={t(signIn === "password" ? "login.password" : "email.clientSecret")}
              type="password"
              {...secret}
            />
          )
        )}
      </fieldset>

      <fieldset className={group}>
        <legend className={groupTitle}>{t("email.sending")}</legend>
        <ServerFields
          protocol="smtp"
          server={{
            host: mailbox?.smtp_host ?? "",
            port: mailbox?.smtp_port ?? 587,
            tls: mailbox?.smtp_tls ?? "starttls",
          }}
        />
      </fieldset>

      <fieldset className={group}>
        <legend className={groupTitle}>{t("email.receiving")}</legend>
        <ServerFields
          protocol="imap"
          server={{
            host: mailbox?.imap_host ?? "",
            port: mailbox?.imap_port ?? 993,
            tls: mailbox?.imap_tls ?? "tls",
          }}
          hint={t("email.imapHint")}
          onHostChange={(host) => setReceives(host !== "")}
        />
        <TextField
          label={t("email.folder")}
          name="imap_folder"
          defaultValue={mailbox?.imap_folder ?? "INBOX"}
          maxLength={200}
          required
        />
        {/* Chosen once the projects are there, or the stored one would get lost. */}
        <SelectField
          key={projects.data ? "loaded" : "loading"}
          label={t("email.project")}
          hint={t("email.projectHint")}
          name="project"
          defaultValue={mailbox?.project ?? ""}
          required={receives}
        >
          <option value="">{t("common.none")}</option>
          {projects.data
            ?.filter((project) => !project.is_archived || project.key === mailbox?.project)
            .map((project) => (
              <option key={project.key} value={project.key}>
                {`${project.name} (${project.key})`}
              </option>
            ))}
        </SelectField>
        <CheckboxField
          label={t("email.acceptUnknown")}
          hint={t("email.acceptUnknownHint")}
          name="accept_unknown"
          defaultChecked={mailbox?.accept_unknown}
        />
        <CheckboxField
          label={t("email.staffCanReply")}
          hint={t("email.staffCanReplyHint")}
          name="staff_can_reply"
          defaultChecked={mailbox?.staff_can_reply}
        />
      </fieldset>
    </FormDialog>
  );
}

/** How the last attempt to reach a server went. */
function Connection({
  direction,
  checkedAt,
  error,
}: {
  direction: "sending" | "receiving";
  checkedAt: string | null;
  error: string | null;
}) {
  const { t } = useTranslation();
  return (
    <span className={`block ${error ? "text-danger" : ""}`}>
      {t(`email.${direction}`)}
      {": "}
      {!checkedAt && t("email.notTried")}
      {checkedAt && (
        <>
          {error ? t("email.broken", { error }) : t("email.works")}
          {" ("}
          <Time value={checkedAt} />
          {")"}
        </>
      )}
    </span>
  );
}

function MailboxRow({
  mailbox,
  onEdit,
  onDelete,
}: {
  mailbox: Mailbox;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const check = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/email/mailboxes/{mailbox_id}/check", {
          params: { path: { mailbox_id: mailbox.id } },
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: emailKey }),
  });
  const button = (label: string) => ({ "aria-label": `${label}: ${mailbox.address}` });
  return (
    <Row
      title={`${mailbox.name} <${mailbox.address}>`}
      detail={
        <>
          <span className="block">
            {[
              mailbox.is_default && t("email.isDefault"),
              mailbox.project && t("email.newTicketsIn", { project: mailbox.project }),
            ]
              .filter(Boolean)
              .join(" · ")}
          </span>
          <Connection
            direction="sending"
            checkedAt={mailbox.sending_checked_at}
            error={mailbox.sending_error}
          />
          {mailbox.imap_host && (
            <Connection
              direction="receiving"
              checkedAt={mailbox.receiving_checked_at}
              error={mailbox.receiving_error}
            />
          )}
          <span role="status" className="block">
            {check.isPending && t("email.testing")}
            {check.data &&
              (check.data.sending_error || check.data.receiving_error
                ? t("email.testFailed")
                : t("email.testPassed"))}
          </span>
          {check.error && <span className="block text-danger">{t("errors.generic")}</span>}
        </>
      }
      actions={
        <>
          <Button
            {...button(t("email.test"))}
            disabled={check.isPending}
            onClick={() => check.mutate()}
          >
            {t("email.test")}
          </Button>
          <Button {...button(t("common.edit"))} onClick={onEdit}>
            {t("common.edit")}
          </Button>
          <Button {...button(t("common.delete"))} onClick={onDelete}>
            {t("common.delete")}
          </Button>
        </>
      }
    />
  );
}

function Problems() {
  const { t } = useTranslation();
  const client = useQueryClient();
  const problems = useQuery({
    queryKey: [...emailKey, "problems"],
    queryFn: () => unwrap(api.GET("/api/v1/email/problems")),
    refetchInterval: 30_000,
  });
  const retry = useMutation({
    mutationFn: ({ id, direction }: Schemas["EmailProblem"]) =>
      unwrap(
        api.POST("/api/v1/email/problems/{direction}/{message_id}/retry", {
          params: { path: { direction, message_id: id } },
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: emailKey }),
  });
  return (
    <section className="space-y-3">
      <h2 className="font-semibold">{t("email.problems")}</h2>
      <ErrorAlert error={retry.error} messages={{ 404: t("email.problemGone") }} />
      <Loaded query={problems}>
        {(items) =>
          items.length === 0 ? (
            <p className="text-sm text-muted">{t("email.noProblems")}</p>
          ) : (
            <List items={items}>
              {(problem) => {
                const subject = problem.subject || t("email.noSubject");
                return (
                  <Row
                    key={problem.id}
                    title={subject}
                    detail={
                      <>
                        <span className="block">
                          {t(`email.${problem.direction}`, {
                            address: problem.other ?? t("email.unknownAddress"),
                          })}
                          {" · "}
                          <Time value={problem.created_at} />
                        </span>
                        <span className="block text-danger">{problem.reason}</span>
                        <span className="block">
                          {problem.next_attempt_at ? (
                            <>
                              {t("email.nextAttempt")} <Time value={problem.next_attempt_at} />
                            </>
                          ) : (
                            t("email.givenUp")
                          )}
                        </span>
                      </>
                    }
                    actions={
                      <Button
                        aria-label={`${t("common.tryAgain")}: ${subject}`}
                        disabled={retry.isPending}
                        onClick={() => retry.mutate(problem)}
                      >
                        {t("common.tryAgain")}
                      </Button>
                    }
                  />
                );
              }}
            </List>
          )
        }
      </Loaded>
    </section>
  );
}

export function EmailPage() {
  const { t } = useTranslation();
  const [editing, setEditing] = useState<Mailbox | "new" | null>(null);
  const [deleting, setDeleting] = useState<Mailbox | null>(null);
  const mailboxes = useQuery({
    queryKey: [...emailKey, "mailboxes"],
    queryFn: () => unwrap(api.GET("/api/v1/email/mailboxes")),
    refetchInterval: 30_000,
  });
  return (
    <ListPage
      title={t("email.title")}
      hint={t("email.hint")}
      add={t("email.add")}
      onAdd={() => setEditing("new")}
    >
      <Loaded query={mailboxes}>
        {(data) => (
          <List items={data}>
            {(mailbox) => (
              <MailboxRow
                key={mailbox.id}
                mailbox={mailbox}
                onEdit={() => setEditing(mailbox)}
                onDelete={() => setDeleting(mailbox)}
              />
            )}
          </List>
        )}
      </Loaded>
      <Problems />
      {editing && (
        <MailboxDialog
          mailbox={editing === "new" ? undefined : editing}
          onClose={() => setEditing(null)}
        />
      )}
      {deleting && (
        <DeleteDialog
          name={deleting.address}
          refresh={emailKey}
          remove={() =>
            unwrap(
              api.DELETE("/api/v1/email/mailboxes/{mailbox_id}", {
                params: { path: { mailbox_id: deleting.id } },
              }),
            )
          }
          onClose={() => setDeleting(null)}
        />
      )}
    </ListPage>
  );
}
