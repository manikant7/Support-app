import { useMutation, useQueryClient, type QueryKey } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Button, Dialog, ErrorAlert, FormActions } from "./ui";

/** A page with a heading, a button that adds something, and a list. */
export function ListPage({
  title,
  hint,
  add,
  onAdd,
  children,
}: {
  title: string;
  hint?: string;
  add: string;
  onAdd: () => void;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <div className="space-y-4">
      <title>{`${title} · ${t("app.name")}`}</title>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">{title}</h1>
        <Button variant="primary" onClick={onAdd}>
          {add}
        </Button>
      </div>
      {hint && <p className="text-sm text-muted">{hint}</p>}
      {children}
    </div>
  );
}

export function List<T>({ items, children }: { items: T[]; children: (item: T) => ReactNode }) {
  const { t } = useTranslation();
  if (items.length === 0) return <p className="text-muted">{t("admin.empty")}</p>;
  return (
    <ul className="divide-y divide-line rounded border border-line bg-surface">
      {items.map(children)}
    </ul>
  );
}

export function Row({
  title,
  detail,
  actions,
}: {
  title: ReactNode;
  detail?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <li className="flex flex-wrap items-center gap-3 px-4 py-3">
      <div className="mr-auto min-w-0 wrap-anywhere">
        <p className="text-sm font-medium">{title}</p>
        {detail && <p className="text-xs text-muted">{detail}</p>}
      </div>
      {actions}
    </li>
  );
}

/** A dialog with a form that saves one thing and then refreshes a list. */
export function FormDialog({
  title,
  refresh,
  conflict,
  invalid,
  disabled = false,
  save,
  onClose,
  children,
}: {
  title: string;
  refresh: QueryKey;
  /** Explains a 409, usually that the name or key is taken. */
  conflict?: string;
  /** Explains a 422, if more can be said than that something is not valid. */
  invalid?: string;
  disabled?: boolean;
  save: (form: FormData) => Promise<unknown>;
  onClose: () => void;
  children: ReactNode;
}) {
  const client = useQueryClient();
  const mutation = useMutation({
    mutationFn: save,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: refresh });
      onClose();
    },
  });
  return (
    <Dialog title={title} onClose={onClose}>
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          mutation.mutate(new FormData(event.currentTarget));
        }}
      >
        <ErrorAlert
          error={mutation.error}
          messages={{ ...(conflict && { 409: conflict }), ...(invalid && { 422: invalid }) }}
        />
        {children}
        <FormActions pending={mutation.isPending || disabled} onCancel={onClose} />
      </form>
    </Dialog>
  );
}

/** Asks before something is deleted for good. */
export function DeleteDialog({
  name,
  refresh,
  conflict,
  remove,
  onClose,
}: {
  name: string;
  refresh: QueryKey;
  conflict?: string;
  remove: () => Promise<unknown>;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const mutation = useMutation({
    mutationFn: remove,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: refresh });
      onClose();
    },
  });
  return (
    <Dialog title={t("common.deleteName", { name })} onClose={onClose}>
      <div className="space-y-4">
        <ErrorAlert error={mutation.error} messages={conflict ? { 409: conflict } : {}} />
        <p className="text-sm">{t("common.deleteWarning")}</p>
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" disabled={mutation.isPending} onClick={() => mutation.mutate()}>
            {t("common.delete")}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
