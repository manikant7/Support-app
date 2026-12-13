import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { api, ApiError, unwrap, type Schemas } from "../../api";
import { Alert, Button, ErrorAlert, Field, TextAreaField } from "../../components/ui";

type Visibility = Schemas["Visibility"];
const visibilities: Visibility[] = ["public", "internal"];

async function uploadFile(key: string, file: File, visibility: Visibility): Promise<void> {
  const body = new FormData();
  body.set("file", file);
  body.set("visibility", visibility);
  const response = await fetch(`/api/v1/tickets/${key}/attachments`, { method: "POST", body });
  if (!response.ok) throw new ApiError(response.status);
}

/** Writes replies and internal notes, with files. */
export function Composer({ ticketKey: key }: { ticketKey: string }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [visibility, setVisibility] = useState<Visibility>("public");
  const [body, setBody] = useState("");
  const [fileErrors, setFileErrors] = useState<string[]>([]);
  const files = useRef<HTMLInputElement>(null);

  const send = useMutation({
    mutationFn: async () => {
      if (body.trim()) {
        await unwrap(
          api.POST("/api/v1/tickets/{key}/comments", {
            params: { path: { key } },
            body: { body, visibility },
          }),
        );
        // Cleared now, so that a failing file cannot cause the text to be sent twice.
        setBody("");
      }
      const failed: string[] = [];
      for (const file of files.current?.files ?? []) {
        try {
          await uploadFile(key, file, visibility);
        } catch (error) {
          const tooLarge = error instanceof ApiError && error.status === 413;
          failed.push(
            t(tooLarge ? "composer.tooLarge" : "composer.uploadFailed", { name: file.name }),
          );
        }
      }
      if (files.current) files.current.value = "";
      return failed;
    },
    onMutate: () => setFileErrors([]),
    onSuccess: setFileErrors,
    onSettled: () => client.invalidateQueries({ queryKey: ["ticket", key] }),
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
      <ErrorAlert error={send.error} />
      {fileErrors.map((message) => (
        <Alert key={message}>{message}</Alert>
      ))}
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
      <TextAreaField
        label={t(internal ? "composer.internalLabel" : "composer.publicLabel")}
        value={body}
        onChange={(event) => setBody(event.target.value)}
        rows={4}
        maxLength={50_000}
      />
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
