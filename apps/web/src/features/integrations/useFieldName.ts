import { useTranslation } from "react-i18next";

const standard = [
  "title",
  "description",
  "status",
  "priority",
  "impact",
  "urgency",
  "type",
  "assignee",
  "team",
  "requester",
] as const;

/** The name of a field of ours. Custom fields bring their own. */
export function useFieldName() {
  const { t } = useTranslation();
  return (id: string, name: string | null): string => {
    const known = standard.find((item) => item === id);
    return name ?? (known ? t(`integrations.fields.${known}`) : id);
  };
}
