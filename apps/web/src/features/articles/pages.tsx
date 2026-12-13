import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  api,
  articleQuery,
  articlesQuery,
  meQuery,
  projectsQuery,
  unwrap,
  type Schemas,
} from "../../api";
import { List, Row } from "../../components/lists";
import { Markdown } from "../../components/Markdown";
import { Time } from "../../components/Time";
import {
  Button,
  ErrorAlert,
  FormActions,
  Loaded,
  primaryLink,
  SelectField,
  text,
  TextAreaField,
  TextField,
} from "../../components/ui";
import { useSettled } from "./SuggestedArticles";

type Article = Schemas["ArticleOut"];
type Audience = Schemas["Audience"];
const audiences: Audience[] = ["draft", "staff", "customers"];
const LIMIT = 100;

export interface ArticlesSearch {
  q?: string;
}

const useIsStaff = () => {
  const role = useQuery(meQuery).data?.role;
  return role !== undefined && role !== "customer";
};

const listRoute = getRouteApi("/signed-in/articles");

export function ArticlesPage() {
  const { t } = useTranslation();
  const { q: initial = "" } = listRoute.useSearch();
  const navigate = listRoute.useNavigate();
  const isStaff = useIsStaff();
  const [q, setQ] = useState(initial);
  const articles = useQuery(articlesQuery(useSettled(q.trim(), 300), LIMIT));
  return (
    <div className="space-y-4">
      <title>{`${t("articles.title")} · ${t("app.name")}`}</title>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">{t("articles.title")}</h1>
        {isStaff && (
          <Link to="/articles/new" className={primaryLink}>
            {t("articles.add")}
          </Link>
        )}
      </div>
      <div className="max-w-md">
        <TextField
          label={t("articles.search")}
          type="search"
          value={q}
          maxLength={200}
          onChange={(event) => {
            setQ(event.target.value);
            // Kept in the address, for going back to the results.
            const value = event.target.value.trim();
            void navigate({ search: { q: value || undefined }, replace: true });
          }}
        />
      </div>
      <Loaded query={articles}>
        {(found) =>
          found.length === 0 ? (
            <p className="text-muted">{t("articles.empty")}</p>
          ) : (
            <List items={found}>
              {(article) => (
                <Row
                  key={article.id}
                  title={
                    <Link
                      to="/articles/$id"
                      params={{ id: article.id }}
                      className="text-accent underline"
                    >
                      {article.title}
                    </Link>
                  }
                  detail={
                    <>
                      {isStaff && `${t(`articles.audiences.${article.audience}`)} · `}
                      {isStaff && article.project && `${article.project} · `}
                      {t("portal.updated")} <Time value={article.updated_at} />
                    </>
                  }
                />
              )}
            </List>
          )
        }
      </Loaded>
    </div>
  );
}

/** Writes a new article, or changes `article`. */
function ArticleForm({ article, onClose }: { article?: Article; onClose: () => void }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const navigate = useNavigate();
  const projects = useQuery(projectsQuery);
  const save = useMutation({
    mutationFn: (form: FormData) => {
      const body = {
        title: text(form, "title"),
        body: text(form, "body"),
        audience: text(form, "audience") as Audience,
        project: text(form, "project") || null,
      };
      if (!article) return unwrap(api.POST("/api/v1/articles", { body }));
      return unwrap(
        api.PUT("/api/v1/articles/{article_id}", {
          params: { path: { article_id: article.id } },
          body: { ...body, version: article.version },
        }),
      );
    },
    onSuccess: async (saved) => {
      await client.invalidateQueries({ queryKey: ["articles"] });
      if (article) onClose();
      else await navigate({ to: "/articles/$id", params: { id: saved.id } });
    },
    // After a conflict, to show what the other person changed once this form is closed.
    onError: () => client.invalidateQueries({ queryKey: ["articles"] }),
  });
  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate(new FormData(event.currentTarget));
      }}
    >
      <ErrorAlert error={save.error ?? projects.error} messages={{ 409: t("articles.conflict") }} />
      <TextField
        label={t("ticket.title")}
        name="title"
        defaultValue={article?.title}
        maxLength={200}
        required
      />
      <TextAreaField
        label={t("articles.text")}
        hint={t("ticket.descriptionHint")}
        name="body"
        defaultValue={article?.body}
        maxLength={50_000}
        rows={16}
        required
      />
      <div className="grid gap-4 sm:grid-cols-2">
        <SelectField
          label={t("articles.audience")}
          name="audience"
          defaultValue={article?.audience ?? "draft"}
        >
          {audiences.map((audience) => (
            <option key={audience} value={audience}>
              {t(`articles.audiences.${audience}`)}
            </option>
          ))}
        </SelectField>
        <SelectField
          // The choice can only be shown once the projects are loaded.
          key={projects.status}
          label={t("ticket.project")}
          hint={t("articles.projectHint")}
          name="project"
          defaultValue={article?.project ?? ""}
          disabled={!projects.data}
        >
          <option value="">{t("articles.everywhere")}</option>
          {projects.data?.map((project) => (
            <option key={project.key} value={project.key}>
              {project.name}
            </option>
          ))}
        </SelectField>
      </div>
      <FormActions pending={save.isPending || !projects.data} onCancel={onClose} />
    </form>
  );
}

export function NewArticlePage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  return (
    <div className="max-w-3xl space-y-6">
      <title>{`${t("articles.add")} · ${t("app.name")}`}</title>
      <h1 className="text-2xl font-semibold">{t("articles.add")}</h1>
      <ArticleForm onClose={() => void navigate({ to: "/articles" })} />
    </div>
  );
}

function Revisions({ id }: { id: string }) {
  const { t } = useTranslation();
  const revisions = useQuery({
    queryKey: ["articles", id, "revisions"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/articles/{article_id}/revisions", {
          params: { path: { article_id: id } },
        }),
      ),
  });
  return (
    <section aria-labelledby="revisions" className="space-y-3">
      <h2 id="revisions" className="font-semibold">
        {t("articles.versions")}
      </h2>
      <Loaded query={revisions}>
        {(data) => (
          <ol className="space-y-2">
            {data.map((revision) => (
              <li key={revision.version} className="rounded border border-line bg-surface">
                <details>
                  <summary className="cursor-pointer px-4 py-3 text-sm">
                    {t("articles.version", {
                      version: revision.version,
                      name: revision.author.name,
                    })}{" "}
                    <Time value={revision.created_at} /> ·{" "}
                    {t(`articles.audiences.${revision.audience}`)}
                  </summary>
                  <div className="space-y-3 border-t border-line p-4">
                    <p className="font-semibold">{revision.title}</p>
                    <Markdown>{revision.body}</Markdown>
                  </div>
                </details>
              </li>
            ))}
          </ol>
        )}
      </Loaded>
    </section>
  );
}

const articleRoute = getRouteApi("/signed-in/articles/$id");

export function ArticlePage() {
  const { t } = useTranslation();
  const { id } = articleRoute.useParams();
  const isStaff = useIsStaff();
  // The article as it was when editing began, so that changes made since then are noticed.
  const [editing, setEditing] = useState<Article | null>(null);
  const [showVersions, setShowVersions] = useState(false);
  return (
    <div className="max-w-3xl space-y-4">
      <p className="text-sm">
        <Link to="/articles" className="text-accent underline">
          {t("articles.title")}
        </Link>
      </p>
      <Loaded query={useQuery(articleQuery(id))} messages={{ 404: t("articles.notFound") }}>
        {(article) => (
          <>
            <title>{`${article.title} · ${t("app.name")}`}</title>
            {editing ? (
              <>
                <h1 className="text-2xl font-semibold">
                  {t("admin.editName", { name: editing.title })}
                </h1>
                <ArticleForm article={editing} onClose={() => setEditing(null)} />
              </>
            ) : (
              <article className="space-y-6">
                <div className="space-y-1">
                  <h1 className="text-2xl font-semibold wrap-anywhere">{article.title}</h1>
                  <p className="text-xs text-muted">
                    {isStaff && `${t(`articles.audiences.${article.audience}`)} · `}
                    {isStaff && article.project && `${article.project} · `}
                    {t("portal.updated")} <Time value={article.updated_at} />
                  </p>
                </div>
                <Markdown>{article.body}</Markdown>
                {isStaff && (
                  <div className="flex gap-2">
                    <Button onClick={() => setEditing(article)}>{t("common.edit")}</Button>
                    <Button
                      aria-expanded={showVersions}
                      onClick={() => setShowVersions(!showVersions)}
                    >
                      {t("articles.versions")}
                    </Button>
                  </div>
                )}
              </article>
            )}
            {isStaff && showVersions && !editing && <Revisions id={id} />}
          </>
        )}
      </Loaded>
    </div>
  );
}
