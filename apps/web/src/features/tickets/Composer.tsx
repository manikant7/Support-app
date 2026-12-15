import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { TFunction } from "i18next";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { api, ApiError, unwrap, type Schemas } from "../../api";
import { Alert, Button, ErrorAlert, Field } from "../../components/ui";
import { MentionField } from "./MentionField";
import { withLinks, type Mention } from "./mentions";
import { ReplyPicker } from "./ReplyPicker";

type Visibility = Schemas["Visibility"];
const visibilities: Visibility[] = ["public", "internal"];
/** The server accepts 50,000 characters. This leaves room for the links to 20 people. */
const MAX_LENGTH = 49_000;

async function uploadFile(key: string, file: File, visibility: Visibility): Promise<void> {
  const body = new FormData();
  body.set("file", file);
  body.set("visibility", visibility);
  const response = await fetch(`/api/v1/tickets/${key}/attachments`, { method: "POST", body });
  if (!response.ok) throw new ApiError(response.status);
}

/** Uploads files one after the other. Returns a message for each one that failed. */
export async function uploadFiles(
  t: TFunction,
  key: string,
  files: Iterable<File>,
  visibility: Visibility,
): Promise<string[]> {
  const failed: string[] = [];
  for (const file of files) {
    try {
      await uploadFile(key, file, visibility);
    } catch (error) {
      const tooLarge = error instanceof ApiError && error.status === 413;
      failed.push(t(tooLarge ? "composer.tooLarge" : "composer.uploadFailed", { name: file.name }));
    }
  }
  return failed;
}

/** Writes replies, with files. Staff can also write internal notes. */
export function Composer({ ticketKey: key, isStaff }: { ticketKey: string; isStaff: boolean }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [visibility, setVisibility] = useState<Visibility>("public");
  const [body, setBody] = useState("");
  const [mentions, setMentions] = useState<Mention[]>([]);
  const [fileErrors, setFileErrors] = useState<string[]>([]);
  const files = useRef<HTMLInputElement>(null);

  const send = useMutation({
    mutationFn: async () => {
      if (body.trim()) {
        await unwrap(
          api.POST("/api/v1/tickets/{key}/comments", {
            params: { path: { key } },
            body: { body: withLinks(body, mentions), visibility },
          }),
        );
        // Cleared now, so that a failing file cannot cause the text to be sent twice.
        setBody("");
        setMentions([]);
      }
      const failed = await uploadFiles(t, key, files.current?.files ?? [], visibility);
      if (files.current) files.current.value = "";
      return failed;
    },
    onMutate: () => setFileErrors([]),
    onSuccess: setFileErrors,
    // Also the list, because a reply can change the status.
    onSettled: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: ["ticket", key] }),
        client.invalidateQueries({ queryKey: ["tickets"] }),
      ]),
  });

  const internal = visibility === "internal";
  const submit = () => {
    const hasContent = body.trim() !== "" || (files.current?.files?.length ?? 0) > 0;
    if (hasContent && !send.isPending) send.mutate();
  };

  return (
    <form
      className={`space-y-3 rounded border p-3 ${internal ? "border-note-line bg-note" : "border-line bg-surface"}`}
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
      onKeyDown={(event) => {
        if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) submit();
      }}
    >
      <ErrorAlert
        error={send.error}
        messages={{ 409: t("portal.closed"), 422: t("notifications.mentions.refused") }}
      />
      {fileErrors.map((message) => (
        <Alert key={message}>{message}</Alert>
      ))}
      {isStaff && (
        <fieldset className="flex gap-4 text-sm">
          <legend className="sr-only">{t("composer.kind")}</legend>
          {visibilities.map((option) => (
            <label key={option} className="flex items-center gap-1.5">
              <input
                type="radio"
                name="visibility"
                className="accent-accent"
                checked={visibility === option}
                onChange={() => setVisibility(option)}
              />
              {t(`composer.${option}`)}
            </label>
          ))}
        </fieldset>
      )}
      <MentionField
        ticketKey={key}
        visibility={visibility}
        label={t(
          internal
            ? "composer.internalLabel"
            : isStaff
              ? "composer.publicLabel"
              : "composer.customerLabel",
        )}
        value={body}
        chosen={mentions}
        onChange={setBody}
        onChoose={setMentions}
        rows={4}
        maxLength={MAX_LENGTH}
      />
      {isStaff && <ReplyPicker ticketKey={key} />}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <Field label={t("composer.attach")}>
          {(ids) => <input {...ids} ref={files} type="file" multiple className="file-input" />}
        </Field>
        <Button type="submit" variant="primary" disabled={send.isPending}>
          {t(internal ? "composer.sendInternal" : "composer.sendPublic")}
        </Button>
      </div>
    </form>
  );
}
