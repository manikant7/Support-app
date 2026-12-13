import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api, customerOrgsQuery, meQuery, unwrap, type Role, type User } from "../../api";
import {
  CheckboxField,
  Dialog,
  ErrorAlert,
  FormActions,
  SelectField,
  text,
  TextField,
} from "../../components/ui";

/** Adds a person, or edits `user`. */
export function UserDialog({
  user,
  roles,
  onClose,
  onSaved,
}: {
  user?: User;
  roles: Role[];
  onClose: () => void;
  onSaved?: (user: User) => void;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const orgs = useQuery(customerOrgsQuery);
  const isMe = useQuery(meQuery).data?.id === user?.id;
  const [role, setRole] = useState<Role>(user?.role ?? roles[0] ?? "customer");

  const save = useMutation({
    mutationFn: (form: FormData) => {
      const body = {
        name: text(form, "name"),
        email: text(form, "email"),
        customer_org_id: (role === "customer" && text(form, "org")) || null,
      };
      if (!user) return unwrap(api.POST("/api/v1/users", { body: { ...body, role } }));
      // The server refuses changes to your own role and access.
      const access = isMe ? {} : { role, is_active: form.has("active") };
      return unwrap(
        api.PATCH("/api/v1/users/{user_id}", {
          params: { path: { user_id: user.id } },
          body: { ...body, ...access },
        }),
      );
    },
    onSuccess: (saved) => {
      void client.invalidateQueries({ queryKey: ["users"] });
      void client.invalidateQueries({ queryKey: ["teams"] });
      if (isMe) client.setQueryData(meQuery.queryKey, saved);
      onSaved?.(saved);
      onClose();
    },
  });

  return (
    <Dialog
      title={
        user
          ? t("admin.editUser", { name: user.name })
          : t(roles.length > 1 ? "admin.addUser" : "ticket.addCustomer")
      }
      onClose={onClose}
    >
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate(new FormData(event.currentTarget));
        }}
      >
        <ErrorAlert error={save.error} messages={{ 409: t("errors.emailTaken") }} />
        <TextField
          label={t("common.name")}
          name="name"
          defaultValue={user?.name}
          maxLength={200}
          required
        />
        <TextField
          label={t("common.email")}
          name="email"
          type="email"
          defaultValue={user?.email}
          maxLength={320}
          required
        />
        {roles.length > 1 && (
          <SelectField
            label={t("admin.role")}
            value={role}
            disabled={isMe}
            onChange={(event) => setRole(event.target.value as Role)}
          >
            {roles.map((option) => (
              <option key={option} value={option}>
                {t(`roles.${option}`)}
              </option>
            ))}
          </SelectField>
        )}
        {role === "customer" && (
          <SelectField
            // The choice can only be shown once the organisations are loaded.
            key={orgs.status}
            label={t("ticket.customerOrg")}
            name="org"
            defaultValue={user?.customer_org?.id}
            disabled={!orgs.data}
          >
            <option value="">{t("common.none")}</option>
            {orgs.data?.map((org) => (
              <option key={org.id} value={org.id}>
                {org.name}
              </option>
            ))}
          </SelectField>
        )}
        {user && !isMe && (
          <CheckboxField label={t("admin.active")} name="active" defaultChecked={user.is_active} />
        )}
        <FormActions pending={save.isPending || !orgs.data} onCancel={onClose} />
      </form>
    </Dialog>
  );
}
