import { useState } from "react";
import { useTranslation } from "react-i18next";
import { applyTheme, getTheme, themes, type Theme } from "../theme";

export function ThemeSelect() {
  const { t } = useTranslation();
  const [theme, setTheme] = useState(getTheme);

  return (
    <label className="flex items-center gap-2 text-sm text-muted">
      {t("theme.label")}
      <select
        className="rounded border border-line bg-surface px-2 py-1 text-ink"
        value={theme}
        onChange={(event) => {
          const next = event.target.value as Theme;
          applyTheme(next);
          setTheme(next);
        }}
      >
        {themes.map((option) => (
          <option key={option} value={option}>
            {t(`theme.${option}`)}
          </option>
        ))}
      </select>
    </label>
  );
}
