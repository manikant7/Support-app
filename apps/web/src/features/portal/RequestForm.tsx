import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import {
  api,
  catalogQuery,
  customerFieldsQuery,
  meQuery,
  projectsQuery,
  unwrap,
  type CustomField,
  type Project,
} from "../../api";
import {
  CustomFieldInputs,
  readCustomFields,
  type FieldValue,
} from "../../components/CustomFields";
import { Markdown } from "../../components/Markdown";
import {
  Alert,
  Button,
  ErrorAlert,
  Field,
  Loaded,
  SelectField,
  text,
  TextAreaField,
  TextField,
} from "../../components/ui";
import { SuggestedArticles } from "../articles/SuggestedArticles";
import { uploadFiles } from "../tickets/Composer";

interface Values {
  title: string;
  description: string;
  custom_fields: Record<string, FieldValue>;
}

/** The page of a ticket, which is a different one for customers and staff. */
export function useTicketLink(): "/portal/requests/$key" | "/agent/tickets/$key" {
  const isCustomer = useQuery(meQuery).data?.role === "customer";
  return isCustomer ? "/portal/requests/$key" : "/agent/tickets/$key";
}

/** Asks for something and then shows the new ticket. `children` come first in the form. */
function RequestForm({
  fields,
  create,
  children,
}: {
  fields: CustomField[] | undefined;
  create: (values: Values) => Promise<{ key: string }>;
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const client = useQueryClient();
  const ticketLink = useTicketLink();
  const [title, setTitle] = useState("");

  const send = useMutation({
    mutationFn: async (form: FormData) => {
      const { key } = await create({
        title,
        description: text(form, "description"),
        custom_fields: readCustomFields(form, fields ?? []),
      });
      const files = form
        .getAll("files")
        .filter((file): file is File => file instanceof File && file.name !== "");
      return { key, failed: await uploadFiles(t, key, files, "public") };
    },
    onSuccess: async ({ key, failed }) => {
      void client.invalidateQueries({ queryKey: ["tickets"] });
      if (failed.length === 0) await navigate({ to: ticketLink, params: { key } });
    },
  });

  // The request exists now, so the form must not be sent again.
  if (send.data && send.data.failed.length > 0) {
    return (
      <div className="space-y-4">
        <p>{t("portal.sentWithoutFiles")}</p>
        {send.data.failed.map((message) => (
          <Alert key={message}>{message}</Alert>
        ))}
        <Link to={ticketLink} params={{ key: send.data.key }} className="text-accent underline">
          {t("portal.openRequest", { key: send.data.key })}
        </Link>
      </div>
    );
  }
  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        send.mutate(new FormData(event.currentTarget));
      }}
    >
      <ErrorAlert error={send.error} />
      {children}
      <TextField
        label={t("portal.subject")}
        hint={t("portal.subjectHint")}
        value={title}
        onChange={(event) => setTitle(event.target.value)}
        maxLength={200}
        required
      />
      <SuggestedArticles query={title} />
      {fields && <CustomFieldInputs fields={fields} />}
      <TextAreaField
        label={`${t("ticket.description")} (${t("common.optional")})`}
        hint={t("ticket.descriptionHint")}
        name="description"
        maxLength={50_000}
      />
      <Field label={`${t("composer.attach")} (${t("common.optional")})`}>
        {(ids) => <input {...ids} type="file" name="files" multiple className="file-input" />}
      </Field>
      <Button type="submit" variant="primary" disabled={send.isPending || !fields}>
        {t("portal.send")}
      </Button>
    </form>
  );
}

const itemRoute = getRouteApi("/signed-in/catalog/$id");

/** The form of one thing in the catalogue. */
export function CatalogItemPage() {
  const { t } = useTranslation();
  const { id } = itemRoute.useParams();
  return (
    <div className="max-w-2xl space-y-6">
      <Loaded query={useQuery(catalogQuery)}>
        {(items) => {
          const item = items.find((candidate) => candidate.id === id);
          if (!item) return <p className="text-muted">{t("catalog.notFound")}</p>;
          return (
            <>
              <title>{`${item.name} · ${t("app.name")}`}</title>
              <div className="space-y-3">
                <h1 className="text-2xl font-semibold wrap-anywhere">{item.name}</h1>
                {item.instructions ? (
                  <Markdown>{item.instructions}</Markdown>
                ) : (
                  item.summary && <p>{item.summary}</p>
                )}
              </div>
              <RequestForm
                key={item.id}
                fields={item.fields}
                create={(body) =>
                  unwrap(
                    api.POST("/api/v1/catalog/{item_id}/requests", {
                      params: { path: { item_id: item.id } },
                      body,
                    }),
                  )
                }
              />
            </>
          );
        }}
      </Loaded>
    </div>
  );
}

function GeneralRequestForm({ projects }: { projects: Project[] }) {
  const { t } = useTranslation();
  const [project, setProject] = useState(projects[0]?.key ?? "");
  const fields = useQuery(customerFieldsQuery(project));
  return (
    <>
      <ErrorAlert error={fields.error} />
      <RequestForm
        fields={fields.data}
        create={(values) => unwrap(api.POST("/api/v1/tickets", { body: { project, ...values } }))}
      >
        {projects.length > 1 && (
          <SelectField
            label={t("portal.area")}
            value={project}
            onChange={(event) => setProject(event.target.value)}
          >
            {projects.map((option) => (
              <option key={option.key} value={option.key}>
                {option.name}
              </option>
            ))}
          </SelectField>
        )}
      </RequestForm>
    </>
  );
}

/** For customers who do not find what they need in the catalogue. */
export function NewRequestPage() {
  const { t } = useTranslation();
  return (
    <div className="max-w-2xl space-y-6">
      <title>{`${t("portal.other")} · ${t("app.name")}`}</title>
      <h1 className="text-2xl font-semibold">{t("portal.other")}</h1>
      <Loaded query={useQuery(projectsQuery)}>
        {(all) => {
          const open = all.filter((project) => !project.is_archived);
          if (open.length === 0) return <p className="text-muted">{t("portal.nowhere")}</p>;
          return <GeneralRequestForm projects={open} />;
        }}
      </Loaded>
    </div>
  );
}
