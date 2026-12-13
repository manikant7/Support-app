import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import { useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { api, meQuery, passwordEmailQuery, unwrap } from "../../api";
import { Alert, Button, ErrorAlert, text, TextField } from "../../components/ui";
import { NotificationSettings } from "../notifications/NotificationSettings";

function CenteredPage({ title, children }: { title: string; children: ReactNode }) {
  const { t } = useTranslation();
  return (
    <main className="mx-auto max-w-sm px-4 py-16">
      <title>{`${title} · ${t("app.name")}`}</title>
      <p className="mb-6 font-semibold">{t("app.name")}</p>
      <div className="space-y-4 rounded-lg border border-line bg-surface p-6">
        <h1 className="text-xl font-semibold">{title}</h1>
        {children}
      </div>
    </main>
  );
}

export interface LoginSearch {
  return_to?: string;
  error?: "oidc_failed" | "oidc_no_account";
  password_set?: true;
}

const loginRoute = getRouteApi("/login");

export function LoginPage() {
  const { t } = useTranslation();
  const { return_to: returnTo = "/", error, password_set: passwordSet } = loginRoute.useSearch();
  const client = useQueryClient();
  const navigate = useNavigate();
  const options = useQuery({
    queryKey: ["sign-in-options"],
    queryFn: () => unwrap(api.GET("/api/v1/auth/options")),
  });
  const canEmail = useQuery(passwordEmailQuery).data?.available;
  const login = useMutation({
    mutationFn: (body: { email: string; password: string }) =>
      unwrap(api.POST("/api/v1/auth/login", { body })),
    onSuccess: async (user) => {
      client.clear();
      client.setQueryData(meQuery.queryKey, user);
      await navigate({ href: returnTo, replace: true });
    },
  });

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    login.mutate({ email: text(form, "email"), password: text(form, "password") });
  };

  return (
    <CenteredPage title={t("login.title")}>
      {passwordSet && (
        <p role="status" className="text-sm text-ok">
          {t("login.passwordSet")}
        </p>
      )}
      {error && !login.error && <Alert>{t(`login.${error}`)}</Alert>}
      <ErrorAlert
        error={login.error}
        messages={{ 401: t("login.wrong"), 422: t("login.wrong"), 429: t("login.tooMany") }}
      />
      {options.data?.oidc_name && (
        <a
          href={`/api/v1/auth/oidc/login?return_to=${encodeURIComponent(returnTo)}`}
          className="block rounded border border-line-strong px-3 py-1.5 text-center text-sm font-medium hover:bg-canvas"
        >
          {t("login.oidc", { name: options.data.oidc_name })}
        </a>
      )}
      <form onSubmit={onSubmit} className="space-y-4">
        <TextField
          label={t("common.email")}
          name="email"
          type="email"
          autoComplete="username"
          required
        />
        <TextField
          label={t("login.password")}
          name="password"
          type="password"
          autoComplete="current-password"
          required
        />
        <Button type="submit" variant="primary" className="w-full" disabled={login.isPending}>
          {t("login.submit")}
        </Button>
      </form>
      {canEmail ? (
        <Link to="/forgot-password" className="inline-block text-sm text-accent underline">
          {t("email.forgot.link")}
        </Link>
      ) : (
        <p className="text-xs text-muted">{t("login.forgot")}</p>
      )}
    </CenteredPage>
  );
}

export function ForgotPasswordPage() {
  const { t } = useTranslation();
  const request = useMutation({
    mutationFn: (email: string) =>
      unwrap(api.POST("/api/v1/auth/forgot-password", { body: { email } })),
  });
  return (
    <CenteredPage title={t("email.forgot.title")}>
      <ErrorAlert
        error={request.error}
        messages={{ 409: t("login.forgot"), 429: t("email.forgot.tooMany") }}
      />
      {/* The same for everyone, so that nobody can find out who has an account. */}
      <p role="status" className="text-sm">
        {request.isSuccess && t("email.forgot.sent")}
      </p>
      {!request.isSuccess && (
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            request.mutate(text(new FormData(event.currentTarget), "email"));
          }}
        >
          <TextField
            label={t("common.email")}
            hint={t("email.forgot.hint")}
            name="email"
            type="email"
            autoComplete="username"
            required
          />
          <Button type="submit" variant="primary" className="w-full" disabled={request.isPending}>
            {t("email.forgot.submit")}
          </Button>
        </form>
      )}
      <Link to="/login" className="inline-block text-sm text-accent underline">
        {t("email.forgot.back")}
      </Link>
    </CenteredPage>
  );
}

/** Two fields for a new password, with a check that they are the same. */
function NewPasswordForm({
  submit,
  pending,
  onSubmit,
  children,
}: {
  submit: string;
  pending: boolean;
  onSubmit: (newPassword: string, form: FormData) => void;
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  const [mismatch, setMismatch] = useState(false);
  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        const same = text(form, "new") === text(form, "repeat");
        setMismatch(!same);
        if (same) onSubmit(text(form, "new"), form);
      }}
    >
      {mismatch && <Alert>{t("password.mismatch")}</Alert>}
      {children}
      <TextField
        label={t("password.new")}
        hint={t("password.hint")}
        name="new"
        type="password"
        autoComplete="new-password"
        minLength={12}
        maxLength={200}
        required
      />
      <TextField
        label={t("password.repeat")}
        name="repeat"
        type="password"
        autoComplete="new-password"
        required
      />
      <Button type="submit" variant="primary" disabled={pending}>
        {submit}
      </Button>
    </form>
  );
}

export function SetPasswordPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const setPassword = useMutation({
    mutationFn: (newPassword: string) =>
      unwrap(
        api.POST("/api/v1/auth/password-link", {
          // After the #, so that browsers never send it to the web server.
          body: { token: window.location.hash.slice(1), new_password: newPassword },
        }),
      ),
    onSuccess: () => navigate({ to: "/login", search: { password_set: true }, replace: true }),
  });
  return (
    <CenteredPage title={t("password.title")}>
      <ErrorAlert error={setPassword.error} messages={{ 400: t("password.badLink") }} />
      <NewPasswordForm
        submit={t("common.save")}
        pending={setPassword.isPending}
        onSubmit={(newPassword) => setPassword.mutate(newPassword)}
      />
    </CenteredPage>
  );
}

export function AccountPage() {
  const { t } = useTranslation();
  const me = useQuery(meQuery).data;
  const change = useMutation({
    mutationFn: (body: { current_password: string; new_password: string }) =>
      unwrap(api.POST("/api/v1/auth/password", { body })),
  });
  return (
    <div className="max-w-sm space-y-8">
      <title>{`${t("account.title")} · ${t("app.name")}`}</title>
      <h1 className="text-2xl font-semibold">{t("account.title")}</h1>
      {me && (
        <p className="text-sm text-muted">
          {me.name} · {me.email} · {t(`roles.${me.role}`)}
        </p>
      )}
      <NotificationSettings />
      <section className="space-y-4">
        <h2 className="font-semibold">{t("password.change")}</h2>
        <ErrorAlert error={change.error} messages={{ 400: t("password.wrongCurrent") }} />
        {change.isSuccess && (
          <p role="status" className="text-sm text-ok">
            {t("password.changed")}
          </p>
        )}
        <NewPasswordForm
          // Starts empty again after a change.
          key={change.isSuccess ? change.submittedAt : 0}
          submit={t("password.change")}
          pending={change.isPending}
          onSubmit={(newPassword, form) =>
            change.mutate({ current_password: text(form, "current"), new_password: newPassword })
          }
        >
          <TextField
            label={t("password.current")}
            name="current"
            type="password"
            autoComplete="current-password"
            required
          />
        </NewPasswordForm>
      </section>
    </div>
  );
}
