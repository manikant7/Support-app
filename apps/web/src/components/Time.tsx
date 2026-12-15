import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["day", 86_400],
  ["hour", 3_600],
  ["minute", 60],
];
const RELATIVE_LIMIT_SECONDS = 7 * 86_400;

export function formatTime(value: string, locale: string, now = Date.now()): string {
  const date = new Date(value);
  const seconds = (date.getTime() - now) / 1000;
  if (Math.abs(seconds) > RELATIVE_LIMIT_SECONDS) {
    return date.toLocaleDateString(locale, { dateStyle: "medium" });
  }
  const format = new Intl.RelativeTimeFormat(locale, { numeric: "auto" });
  for (const [unit, size] of UNITS) {
    if (Math.abs(seconds) >= size) return format.format(Math.trunc(seconds / size), unit);
  }
  return format.format(0, "second");
}

/** The current time, updated once a minute. */
export function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}

/** "5 minutes ago", with the exact time as a tooltip. */
export function Time({ value }: { value: string }) {
  const { i18n } = useTranslation();
  // A value that arrived since the last tick must not seem to be in the future.
  useNow();
  return (
    <time dateTime={value} title={new Date(value).toLocaleString(i18n.language)}>
      {formatTime(value, i18n.language)}
    </time>
  );
}
