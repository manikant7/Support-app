import type { TFunction } from "i18next";

/** "2h 30m". */
export function formatMinutes(t: TFunction, minutes: number): string {
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  const parts = [];
  if (hours > 0) parts.push(t("duration.hours", { value: hours }));
  if (rest > 0 || hours === 0) parts.push(t("duration.minutes", { value: rest }));
  return parts.join(" ");
}

/** Minutes for "2h 30m", "2.5h", "45m" or "45". Null if it is something else. */
export function parseMinutes(value: string): number | null {
  const match = /^(?:(\d+(?:[.,]\d+)?)\s*h)?\s*(?:(\d+)\s*m?)?$/i.exec(value.trim());
  if (!match || (match[1] === undefined && match[2] === undefined)) return null;
  const minutes = Number((match[1] ?? "0").replace(",", ".")) * 60 + Number(match[2] ?? "0");
  const rounded = Math.round(minutes);
  return rounded > 0 ? rounded : null;
}
