import { getRouteApi, Link, useLocation } from "@tanstack/react-router";
import { memo, useEffect, type ComponentProps } from "react";
import { useTranslation } from "react-i18next";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { Guide } from "./guides";
import type { Heading } from "./headings";

const indexRoute = getRouteApi("/signed-in/help");
const guideRoute = getRouteApi("/signed-in/help/$guide");

/** The headings of one level, each with those below it. */
function nest(headings: Heading[]) {
  const sections: { heading: Heading; parts: Heading[] }[] = [];
  for (const heading of headings) {
    if (heading.level === 2) sections.push({ heading, parts: [] });
    else if (heading.level === 3) sections.at(-1)?.parts.push(heading);
  }
  return sections;
}

function HeadingLink({ guide, heading }: { guide: Guide; heading: Heading }) {
  return (
    <Link
      to="/help/$guide"
      params={{ guide: guide.id }}
      hash={heading.id}
      activeOptions={{ includeHash: true }}
      className="inline-block py-1 hover:text-ink hover:underline"
      activeProps={{ className: "font-semibold text-accent" }}
      inactiveProps={{ className: "text-muted" }}
    >
      {heading.text}
    </Link>
  );
}

function GuideIndex({ guide }: { guide: Guide }) {
  return (
    <ul className="text-sm">
      {nest(guide.headings).map(({ heading, parts }) => (
        <li key={heading.id}>
          <HeadingLink guide={guide} heading={heading} />
          {parts.length > 0 && (
            <ul className="ml-1 border-l border-line pl-3">
              {parts.map((part) => (
                <li key={part.id}>
                  <HeadingLink guide={guide} heading={part} />
                </li>
              ))}
            </ul>
          )}
        </li>
      ))}
    </ul>
  );
}

/** Everything there is to read. */
export function HelpPage() {
  const { t } = useTranslation();
  const { guides } = indexRoute.useLoaderData();
  return (
    <div className="space-y-8">
      <title>{t("help.title")}</title>
      <h1 className="text-2xl font-semibold">{t("help.title")}</h1>
      {(["everyone", "admins"] as const).map((audience) => (
        <section key={audience} className="space-y-3">
          <h2 className="font-semibold">{t(`help.${audience}`)}</h2>
          <div className={audience === "admins" ? "grid items-start gap-4 md:grid-cols-3" : ""}>
            {guides
              .filter((guide) => guide.audience === audience)
              .map((guide) => (
                <section
                  key={guide.id}
                  className="space-y-2 rounded border border-line bg-surface p-4"
                >
                  <h3>
                    <Link
                      to="/help/$guide"
                      params={{ guide: guide.id }}
                      className="font-medium text-accent underline"
                    >
                      {guide.title}
                    </Link>
                  </h3>
                  <div className={audience === "everyone" ? "gap-8 sm:columns-2 md:columns-3" : ""}>
                    <GuideIndex guide={guide} />
                  </div>
                </section>
              ))}
          </div>
        </section>
      ))}
    </div>
  );
}

interface PageNode {
  type: string;
  position?: { start: { line: number } };
  properties?: Record<string, unknown>;
}

/** Lets links lead to headings, and the focus follow. */
const markHeadings = (headings: Heading[]) => (tree: { children: PageNode[] }) => {
  const ids = new Map(headings.map(({ line, id }) => [line, id]));
  for (const node of tree.children) {
    const id = ids.get(node.position?.start.line ?? 0);
    if (id && node.type === "element") node.properties = { ...node.properties, id, tabIndex: -1 };
  }
};

function GuideLink({ href = "", children }: ComponentProps<"a">) {
  const { t } = useTranslation();
  const { guide, resolveLink } = guideRoute.useLoaderData();
  const target = resolveLink(guide.id, href);
  if (!target) return <>{children}</>;
  if ("url" in target) {
    return (
      <a href={target.url} target="_blank" rel="noopener noreferrer">
        {children}
        <span className="sr-only"> {t("common.newTab")}</span>
      </a>
    );
  }
  return (
    <Link
      to="/help/$guide"
      params={{ guide: target.guide }}
      hash={target.hash}
      activeOptions={{ includeHash: true }}
    >
      {children}
    </Link>
  );
}

const components = {
  a: ({ href, children }: ComponentProps<"a">) => <GuideLink href={href}>{children}</GuideLink>,
};

const GuideText = memo(function GuideText({ guide }: { guide: Guide }) {
  return (
    <article className="markdown guide min-w-0">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[[markHeadings, guide.headings]]}
        components={components}
      >
        {guide.text}
      </ReactMarkdown>
    </article>
  );
});

/** One guide, with its index beside it. */
export function GuidePage() {
  const { t } = useTranslation();
  const { guides, guide } = guideRoute.useLoaderData();
  const hash = useLocation({ select: (location) => location.hash });

  // Keyboards and screen readers continue from the place that was chosen.
  useEffect(() => {
    if (hash) document.getElementById(hash)?.focus({ preventScroll: true });
  }, [guide, hash]);

  return (
    <div className="space-y-4">
      <title>{`${guide.title} · ${t("help.title")}`}</title>
      <nav aria-label={t("help.guides")} className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
        <Link to="/help" activeOptions={{ exact: true }} className="py-1 text-accent underline">
          {t("help.all")}
        </Link>
        {guides.map((item) => (
          <Link
            key={item.id}
            to="/help/$guide"
            params={{ guide: item.id }}
            className="py-1"
            activeProps={{ className: "font-semibold text-accent" }}
            inactiveProps={{ className: "text-muted hover:text-ink" }}
          >
            {item.title}
          </Link>
        ))}
      </nav>
      <div className="grid gap-6 md:grid-cols-[15rem_minmax(0,1fr)]">
        <nav
          aria-label={t("help.contents")}
          className="md:sticky md:top-4 md:max-h-[calc(100vh-2rem)] md:self-start md:overflow-y-auto"
        >
          <details open={window.matchMedia("(min-width: 48rem)").matches}>
            <summary className="cursor-pointer py-1 text-sm font-semibold">
              {t("help.contents")}
            </summary>
            <GuideIndex guide={guide} />
          </details>
        </nav>
        <GuideText guide={guide} />
      </div>
    </div>
  );
}
