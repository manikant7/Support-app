import { useId } from "react";
import { useTranslation } from "react-i18next";
import { control } from "../../components/ui";
import type { LocalField } from "./queries";

type Choice = LocalField["choices"][number];

/** One row for every value of one side, where the value of the other side is chosen. */
export function ValueTable({
  title,
  from,
  to,
  pairs,
  onChange,
}: {
  title: string;
  from: Choice[];
  to: Choice[];
  pairs: Record<string, string>;
  onChange: (pairs: Record<string, string>) => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  const isMapped = (choice: Choice) => to.some((other) => other.id === pairs[choice.id]);
  const missing = from.filter((choice) => !isMapped(choice)).length;
  return (
    <fieldset className="min-w-0 space-y-2">
      <legend className="mb-1 text-sm font-medium">
        {title}{" "}
        {missing > 0 && (
          <span className="text-warning">
            {t("integrations.mapping.unmapped", { count: missing })}
          </span>
        )}
      </legend>
      {from.map((choice) => {
        const mapped = isMapped(choice);
        const inputId = `${id}-${choice.id}`;
        return (
          <div key={choice.id} className="grid grid-cols-2 items-center gap-2">
            <label htmlFor={inputId} className="text-sm wrap-anywhere">
              {choice.name}
            </label>
            <select
              id={inputId}
              className={`${control} ${mapped ? "" : "border-warning text-warning"}`}
              value={mapped ? pairs[choice.id] : ""}
              onChange={(event) => {
                const rest = Object.entries(pairs).filter(([key]) => key !== choice.id);
                const value = event.target.value;
                onChange(Object.fromEntries(value ? [...rest, [choice.id, value]] : rest));
              }}
            >
              <option value="">{t("integrations.mapping.notMapped")}</option>
              {to.map((other) => (
                <option key={other.id} value={other.id}>
                  {other.name}
                </option>
              ))}
            </select>
          </div>
        );
      })}
    </fieldset>
  );
}
