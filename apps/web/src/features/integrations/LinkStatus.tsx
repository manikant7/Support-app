import { useTranslation } from "react-i18next";
import type { ProjectLink } from "./queries";

/** Such as "Running", or "Copying existing tickets: 20 of 150". */
export function LinkStatus({ link }: { link: ProjectLink }) {
  const { t } = useTranslation();
  const { found, waiting, is_listed } = link.progress;
  if (link.state === "active" && link.direction !== "out") {
    if (!is_listed) return t("integrations.link.listing", { count: found });
    if (waiting > 0) {
      return t("integrations.link.importing", { done: found - waiting, total: found });
    }
  }
  return t(`integrations.linkStates.${link.state}`);
}
