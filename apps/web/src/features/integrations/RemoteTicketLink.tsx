import { useTranslation } from "react-i18next";

/** The key of a ticket in another system, which leads there. The address comes from that system, so
 * only addresses of web pages are trusted. */
export function RemoteTicketLink({ name, url }: { name: string; url: string | null }) {
  const { t } = useTranslation();
  if (!url || !/^https?:\/\//i.test(url)) return <>{name}</>;
  return (
    <a
      href={url}
      target="_blank"
      rel="noopener noreferrer"
      className="text-accent underline"
      aria-label={`${name} ${t("common.newTab")}`}
    >
      {name}
    </a>
  );
}
