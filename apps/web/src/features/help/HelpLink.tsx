import { Link } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";

/** Opens the help in a tab of its own, so that nothing that is being written gets lost. */
export function HelpLink() {
  const { t } = useTranslation();
  const label = `${t("help.title")} ${t("common.newTab")}`;
  return (
    <Link
      to="/help"
      target="support-app-help"
      aria-label={label}
      title={label}
      className="rounded p-1.5 hover:bg-canvas"
      activeProps={{ className: "text-accent" }}
    >
      <svg viewBox="0 0 24 24" aria-hidden="true" className="size-5 fill-none stroke-current">
        <circle cx="12" cy="12" r="9" strokeWidth="1.8" />
        <path
          d="M9.4 9.4a2.7 2.7 0 1 1 3.9 2.4c-.9.5-1.3 1-1.3 2M12 16.9v.1"
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </Link>
  );
}
