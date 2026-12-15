import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { articlesQuery } from "../../api";

const DELAY_MS = 400;
const MIN_LENGTH = 3;
const COUNT = 3;

/** `value`, but only once it has stopped changing for a moment. */
export function useSettled(value: string, delay = DELAY_MS): string {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return settled;
}

/** Articles that may answer a question. They open in a new tab, to keep what was typed. */
export function SuggestedArticles({ query }: { query: string }) {
  const { t } = useTranslation();
  const headingId = useId();
  const q = useSettled(query.trim()).slice(0, 200);
  const enabled = q.length >= MIN_LENGTH;
  const found = useQuery({ ...articlesQuery(q, COUNT), enabled }).data;
  const articles = enabled ? (found ?? []) : [];
  return (
    <div aria-live="polite">
      {articles.length > 0 && (
        <section
          aria-labelledby={headingId}
          className="rounded border border-line bg-surface p-3 text-sm"
        >
          <h2 id={headingId} className="mb-1 font-medium">
            {t("articles.suggested")}
          </h2>
          <ul className="space-y-1">
            {articles.map((article) => (
              <li key={article.id}>
                <Link
                  to="/articles/$id"
                  params={{ id: article.id }}
                  target="_blank"
                  className="text-accent underline"
                >
                  {article.title}
                  <span className="sr-only"> {t("common.newTab")}</span>
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
