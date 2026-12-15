import { useMutation, useQueryClient, type QueryKey } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Alert, Button, ErrorAlert } from "../../components/ui";
import type { Editable, Rows } from "./useRows";

/** Lets an editor start again with what the server saved, such as the IDs of new rows. */
export interface EditSession {
  /** The `key` of the editor. */
  revision: number;
  saved: boolean;
  onSaved: () => void;
  onEdit: () => void;
}

export function useEditSession(): EditSession {
  const [revision, setRevision] = useState(0);
  const [saved, setSaved] = useState(false);
  return {
    revision,
    saved,
    onSaved: () => {
      setRevision((current) => current + 1);
      setSaved(true);
    },
    onEdit: () => setSaved(false),
  };
}

/** Hides data from before this component was opened, also if fetching it again fails. A form that
 * started with old settings would undo a colleague's changes. The query needs a `staleTime` of 0. */
export function useOnlyFresh<Q extends { data: unknown; dataUpdatedAt: number }>(query: Q): Q {
  const [openedAt] = useState(() => Date.now());
  return query.dataUpdatedAt >= openedAt ? query : { ...query, data: undefined };
}

/** A form that replaces one part of the settings as a whole. */
export function SettingsForm({
  hint,
  refresh,
  session,
  save,
  validate,
  children,
}: {
  hint: string;
  refresh: QueryKey[];
  session: EditSession;
  save: () => Promise<unknown>;
  /** Explains why this cannot be saved yet. */
  validate?: () => string | null;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [problem, setProblem] = useState<string | null>(null);
  const mutation = useMutation({
    mutationFn: save,
    onSuccess: async () => {
      await Promise.all(refresh.map((queryKey) => client.invalidateQueries({ queryKey })));
      session.onSaved();
    },
  });
  return (
    <form
      className="space-y-4"
      onChange={session.onEdit}
      onClick={session.onEdit}
      onSubmit={(event) => {
        event.preventDefault();
        const found = validate?.() ?? null;
        setProblem(found);
        if (found === null) mutation.mutate();
      }}
    >
      <p className="text-sm text-muted">{hint}</p>
      {children}
      {problem && <Alert>{problem}</Alert>}
      <ErrorAlert error={mutation.error} messages={{ 409: t("settings.inUse") }} />
      <div className="flex items-center gap-3">
        <Button type="submit" variant="primary" disabled={mutation.isPending}>
          {t("common.save")}
        </Button>
        {session.saved && (
          <p role="status" className="text-sm text-ok">
            {t("settings.saved")}
          </p>
        )}
      </div>
    </form>
  );
}

/** Buttons that move and remove one row. `name` says which, for screen readers. */
export function RowActions<T extends object>({
  list,
  row,
  name,
}: {
  list: Rows<T>;
  row: Editable<T>;
  name: string;
}) {
  const { t } = useTranslation();
  const index = list.rows.findIndex((other) => other.uid === row.uid);
  return (
    <div className="flex gap-1">
      <Button
        aria-label={t("settings.moveUp", { name })}
        disabled={index === 0}
        onClick={() => list.move(row.uid, -1)}
      >
        ↑
      </Button>
      <Button
        aria-label={t("settings.moveDown", { name })}
        disabled={index === list.rows.length - 1}
        onClick={() => list.move(row.uid, 1)}
      >
        ↓
      </Button>
      <Button aria-label={t("settings.remove", { name })} onClick={() => list.remove(row.uid)}>
        ✕
      </Button>
    </div>
  );
}

/** Whether any name is used twice. The server ignores upper and lower case too. */
export const hasDuplicates = (rows: { name: string }[]) =>
  new Set(rows.map((row) => row.name.trim().toLowerCase())).size < rows.length;

export const card = "rounded border border-line bg-surface p-3";
