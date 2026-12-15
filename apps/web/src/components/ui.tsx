import { useEffect, useId, useRef, type ComponentProps, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { ApiError } from "../api";

export const control =
  "w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm text-ink disabled:opacity-60";

export function Button({
  variant = "secondary",
  className = "",
  ...props
}: ComponentProps<"button"> & { variant?: "primary" | "secondary" }) {
  const look =
    variant === "primary"
      ? "bg-accent text-on-accent border-accent hover:opacity-90"
      : "bg-surface border-line-strong hover:bg-canvas";
  return (
    <button
      type="button"
      className={`cursor-pointer rounded border px-3 py-1.5 text-sm font-medium disabled:cursor-default disabled:opacity-60 ${look} ${className}`}
      {...props}
    />
  );
}

/** A label, its control and an optional hint, connected for screen readers. */
export function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: (ids: { id: string; "aria-describedby"?: string }) => ReactNode;
}) {
  const id = useId();
  const hintId = `${id}-hint`;
  return (
    <div>
      <label htmlFor={id} className="mb-1 block text-sm font-medium">
        {label}
      </label>
      {children({ id, "aria-describedby": hint ? hintId : undefined })}
      {hint && (
        <p id={hintId} className="mt-1 text-xs text-muted">
          {hint}
        </p>
      )}
    </div>
  );
}

export function TextField({
  label,
  hint,
  ...props
}: { label: string; hint?: string } & ComponentProps<"input">) {
  return (
    <Field label={label} hint={hint}>
      {(ids) => <input {...ids} className={control} {...props} />}
    </Field>
  );
}

export function TextAreaField({
  label,
  hint,
  ...props
}: { label: string; hint?: string } & ComponentProps<"textarea">) {
  return (
    <Field label={label} hint={hint}>
      {(ids) => <textarea {...ids} rows={6} className={control} {...props} />}
    </Field>
  );
}

export function SelectField({
  label,
  hint,
  ...props
}: { label: string; hint?: string } & ComponentProps<"select">) {
  return (
    <Field label={label} hint={hint}>
      {(ids) => <select {...ids} className={control} {...props} />}
    </Field>
  );
}

export function CheckboxField({
  label,
  hint,
  ...props
}: { label: string; hint?: string } & ComponentProps<"input">) {
  const id = useId();
  return (
    <div>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          className="size-4 accent-accent"
          aria-describedby={hint ? id : undefined}
          {...props}
        />
        {label}
      </label>
      {hint && (
        <p id={id} className="mt-0.5 ml-6 text-xs text-muted">
          {hint}
        </p>
      )}
    </div>
  );
}

const solid =
  "rounded border border-accent bg-accent px-3 py-1.5 text-sm font-medium text-on-accent hover:opacity-90";

/** For router links that look like the main button. */
export const primaryLink = `inline-block ${solid}`;

/** One of several pages or views, as a link in a row of them. */
export const tabLink = (active: boolean) =>
  `-mb-px border-b-2 py-2 text-sm ${
    active
      ? "border-accent font-medium text-accent"
      : "border-transparent text-muted hover:text-ink"
  }`;

export function Alert({ children }: { children: ReactNode }) {
  return (
    <p role="alert" className="rounded border border-danger px-3 py-2 text-sm text-danger">
      {children}
    </p>
  );
}

/** Explains a failed request. `messages` gives statuses a meaning in the current form. */
export function ErrorAlert({
  error,
  messages = {},
}: {
  error: Error | null;
  messages?: Partial<Record<number, string>>;
}) {
  const { t } = useTranslation();
  if (!error) return null;
  let text = t("errors.generic");
  if (error instanceof ApiError) {
    const known: Partial<Record<number, string>> = {
      403: t("errors.notAllowed"),
      422: t("errors.invalid"),
      ...messages,
    };
    text = known[error.status] ?? text;
  } else if (error instanceof TypeError) {
    text = t("errors.network");
  }
  return <Alert>{text}</Alert>;
}

/** Shows a page's loading and error states, and its content once there is data. */
export function Loaded<T>({
  query,
  messages,
  children,
}: {
  query: { data: T | undefined; error: Error | null; refetch: () => unknown };
  messages?: Partial<Record<number, string>>;
  children: (data: T) => ReactNode;
}) {
  const { t } = useTranslation();
  // Data that could not be refreshed is still more useful than an error.
  if (query.data !== undefined) return children(query.data);
  if (query.error) {
    return (
      <div className="space-y-3">
        <ErrorAlert error={query.error} messages={messages} />
        <Button onClick={() => void query.refetch()}>{t("common.tryAgain")}</Button>
      </div>
    );
  }
  return (
    <p role="status" className="text-muted">
      {t("common.loading")}
    </p>
  );
}

/** A modal window. Rendered only while open, so its form always starts fresh. */
export function Dialog({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);
  return (
    <dialog
      ref={ref}
      aria-labelledby={titleId}
      // Escape. Closing is left to the parent, which stops rendering the dialog.
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      className="m-auto w-full max-w-md rounded-lg border border-line bg-surface p-5 text-ink backdrop:bg-black/50"
    >
      <h2 id={titleId} className="mb-4 text-lg font-semibold">
        {title}
      </h2>
      {children}
    </dialog>
  );
}

export function FormActions({
  pending,
  submit,
  onCancel,
}: {
  pending: boolean;
  submit?: string;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="flex justify-end gap-2 pt-2">
      <Button onClick={onCancel}>{t("common.cancel")}</Button>
      <Button type="submit" variant="primary" disabled={pending}>
        {submit ?? t("common.save")}
      </Button>
    </div>
  );
}

/** The text a form field holds when the form is submitted. */
export function text(form: FormData, name: string): string {
  const value = form.get(name);
  return typeof value === "string" ? value : "";
}
