import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api, calendarsQuery, customerOrgsQuery, unwrap, type Ref, type Schemas } from "../../api";
import { formatMinutes, parseMinutes } from "../../components/duration";
import { DeleteDialog, FormDialog, List, ListPage, Row } from "../../components/lists";
import { Button, control, Loaded, SelectField, text, TextField } from "../../components/ui";
import { priorities, type Priority } from "../tickets/shared";
import { card, SettingsForm, useOnlyFresh, type EditSession } from "./SettingsForm";
import { useRows } from "./useRows";

type Calendar = Schemas["CalendarOut"];
type Policy = Schemas["SlaPolicyOut"];
type Metric = Schemas["Metric"];

// Service levels of a project

const metrics: Metric[] = ["first_response", "resolution"];

/** What was typed, such as "2h 30m". */
type TargetTexts = Record<Priority, Record<Metric, string>>;

function makeTargets(value: (priority: Priority, metric: Metric) => string): TargetTexts {
  const forPriority = (priority: Priority) => ({
    first_response: value(priority, "first_response"),
    resolution: value(priority, "resolution"),
  });
  return {
    urgent: forPriority("urgent"),
    high: forPriority("high"),
    normal: forPriority("normal"),
    low: forPriority("low"),
  };
}

interface PolicyRow {
  org: string;
  calendar: string;
  targets: TargetTexts;
}

function SlaEditor({
  projectKey,
  session,
  policies,
  calendars,
  orgs,
}: {
  projectKey: string;
  session: EditSession;
  policies: Policy[];
  calendars: Calendar[];
  orgs: Ref[];
}) {
  const { t } = useTranslation();
  const list = useRows<PolicyRow>(
    policies.map((policy) => ({
      org: policy.customer_org?.id ?? "",
      calendar: policy.calendar.id,
      targets: makeTargets((priority, metric) => {
        const minutes = policy.targets[priority]?.[metric];
        return minutes ? formatMinutes(t, minutes) : "";
      }),
    })),
  );
  return (
    <SettingsForm
      hint={t("settings.slaHint")}
      refresh={[["projects", projectKey, "sla-policies"]]}
      session={session}
      validate={() => {
        if (new Set(list.rows.map((row) => row.org)).size < list.rows.length) {
          return t("settings.duplicatePolicy");
        }
        const wrong = list.rows
          .flatMap((row) => priorities.flatMap((priority) => Object.values(row.targets[priority])))
          .find((value) => value.trim() !== "" && parseMinutes(value) === null);
        return wrong === undefined ? null : t("settings.badDuration", { value: wrong });
      }}
      save={() =>
        unwrap(
          api.PUT("/api/v1/projects/{key}/sla-policies", {
            params: { path: { key: projectKey } },
            body: {
              policies: list.rows.map((row) => ({
                customer_org_id: row.org || null,
                calendar_id: row.calendar,
                targets: Object.fromEntries(
                  priorities.map((priority) => [
                    priority,
                    {
                      first_response: parseMinutes(row.targets[priority].first_response),
                      resolution: parseMinutes(row.targets[priority].resolution),
                    },
                  ]),
                ),
              })),
            },
          }),
        )
      }
    >
      {list.rows.length === 0 && <p className="text-sm">{t("settings.noPolicies")}</p>}
      {list.rows.map((row) => {
        const name = orgs.find((org) => org.id === row.org)?.name ?? t("settings.everyone");
        return (
          <fieldset key={row.uid} className={card}>
            <legend className="sr-only">{name}</legend>
            <div className="space-y-3">
              <div className="grid gap-3 sm:grid-cols-2">
                <SelectField
                  label={t("settings.appliesTo")}
                  value={row.org}
                  onChange={(event) => list.change(row.uid, { org: event.target.value })}
                >
                  <option value="">{t("settings.everyone")}</option>
                  {orgs.map((org) => (
                    <option key={org.id} value={org.id}>
                      {org.name}
                    </option>
                  ))}
                </SelectField>
                <SelectField
                  label={t("settings.calendar")}
                  value={row.calendar}
                  onChange={(event) => list.change(row.uid, { calendar: event.target.value })}
                >
                  {calendars.map((calendar) => (
                    <option key={calendar.id} value={calendar.id}>
                      {calendar.name}
                    </option>
                  ))}
                </SelectField>
              </div>
              <table className="w-full table-fixed text-sm">
                <thead className="text-left text-xs text-muted">
                  <tr>
                    <th className="w-20 py-1 font-medium">{t("ticket.priority")}</th>
                    {metrics.map((metric) => (
                      <th key={metric} className="px-1 py-1 font-medium">
                        {t(`timer.metrics.${metric}`)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {priorities.map((priority) => (
                    <tr key={priority}>
                      <th className="py-1 text-left font-normal">{t(`priorities.${priority}`)}</th>
                      {metrics.map((metric) => (
                        <td key={metric} className="p-1">
                          <input
                            aria-label={`${t(`priorities.${priority}`)}: ${t(`timer.metrics.${metric}`)}`}
                            value={row.targets[priority][metric]}
                            placeholder={t("settings.noTarget")}
                            maxLength={20}
                            className={control}
                            onChange={(event) => {
                              const { value } = event.target;
                              list.change(row.uid, {
                                targets: makeTargets((p, m) =>
                                  p === priority && m === metric ? value : row.targets[p][m],
                                ),
                              });
                            }}
                          />
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
              <Button
                aria-label={t("settings.remove", { name })}
                onClick={() => list.remove(row.uid)}
              >
                {t("common.remove")}
              </Button>
            </div>
          </fieldset>
        );
      })}
      <Button
        onClick={() => {
          const everyone = list.rows.some((row) => row.org === "");
          const free = orgs.find((org) => !list.rows.some((row) => row.org === org.id));
          list.add({
            org: everyone ? (free?.id ?? "") : "",
            calendar: calendars[0]?.id ?? "",
            targets: makeTargets(() => ""),
          });
        }}
      >
        {t("settings.addPolicy")}
      </Button>
    </SettingsForm>
  );
}

export function SlaTab({ projectKey, session }: { projectKey: string; session: EditSession }) {
  const { t } = useTranslation();
  const policies = useOnlyFresh(
    useQuery({
      queryKey: ["projects", projectKey, "sla-policies"],
      queryFn: () =>
        unwrap(
          api.GET("/api/v1/projects/{key}/sla-policies", { params: { path: { key: projectKey } } }),
        ),
      staleTime: 0,
    }),
  );
  const calendars = useQuery(calendarsQuery);
  const orgs = useQuery(customerOrgsQuery);
  const isReady = calendars.data && orgs.data;
  return (
    <Loaded
      query={{
        data: isReady && policies.data,
        error: calendars.error ?? orgs.error ?? policies.error,
        refetch: () => Promise.all([calendars.refetch(), orgs.refetch(), policies.refetch()]),
      }}
    >
      {(data) =>
        calendars.data?.length === 0 ? (
          <p className="text-sm">
            {t("settings.noCalendars")}{" "}
            <Link to="/admin/calendars" className="text-accent underline">
              {t("admin.calendars")}
            </Link>
          </p>
        ) : (
          <SlaEditor
            key={session.revision}
            projectKey={projectKey}
            session={session}
            policies={data}
            calendars={calendars.data ?? []}
            orgs={orgs.data ?? []}
          />
        )
      }
    </Loaded>
  );
}

// Business calendars

// 5 January 2026 is a Monday.
const weekdayName = (locale: string, weekday: number) =>
  new Date(Date.UTC(2026, 0, 5 + weekday)).toLocaleDateString(locale, {
    weekday: "long",
    timeZone: "UTC",
  });

const weekdays = [0, 1, 2, 3, 4, 5, 6];
const officeHours = weekdays
  .slice(0, 5)
  .map((weekday) => ({ weekday, start: "09:00", end: "17:00" }));

const timeZones = () => ["UTC", ...Intl.supportedValuesOf("timeZone").filter((z) => z !== "UTC")];

function CalendarDialog({ calendar, onClose }: { calendar?: Calendar; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const periods = useRows(calendar?.periods ?? officeHours);
  const [holidays, setHolidays] = useState(calendar?.holidays ?? []);
  const [day, setDay] = useState("");
  const zones = timeZones();
  const zone = calendar?.timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone;
  const formatDay = (value: string) =>
    new Date(value).toLocaleDateString(i18n.language, { dateStyle: "medium", timeZone: "UTC" });
  return (
    <FormDialog
      title={calendar ? t("admin.editName", { name: calendar.name }) : t("admin.addCalendar")}
      refresh={calendarsQuery.queryKey}
      conflict={t("errors.nameTaken")}
      invalid={t("admin.calendarInvalid")}
      onClose={onClose}
      save={(form) => {
        const body = {
          name: text(form, "name"),
          timezone: text(form, "timezone"),
          periods: periods.rows.map(({ weekday, start, end }) => ({ weekday, start, end })),
          holidays,
        };
        if (!calendar) return unwrap(api.POST("/api/v1/calendars", { body }));
        return unwrap(
          api.PUT("/api/v1/calendars/{calendar_id}", {
            params: { path: { calendar_id: calendar.id } },
            body,
          }),
        );
      }}
    >
      <TextField
        label={t("common.name")}
        name="name"
        defaultValue={calendar?.name}
        maxLength={200}
        required
      />
      <SelectField label={t("admin.timezone")} name="timezone" defaultValue={zone}>
        {!zones.includes(zone) && <option value={zone}>{zone}</option>}
        {zones.map((option) => (
          <option key={option} value={option}>
            {option}
          </option>
        ))}
      </SelectField>
      <fieldset className="min-w-0">
        <legend className="text-sm font-medium">{t("admin.workingHours")}</legend>
        <p className="mb-2 text-xs text-muted">{t("admin.workingHoursHint")}</p>
        <div className="space-y-2">
          {weekdays.map((weekday) => {
            const name = weekdayName(i18n.language, weekday);
            const rows = periods.rows.filter((row) => row.weekday === weekday);
            return (
              <div key={weekday} className="flex flex-wrap items-start gap-2 text-sm">
                <p className="mr-auto w-24 py-1.5">{name}</p>
                <div className="order-last w-full min-w-0 space-y-1 sm:order-none sm:w-auto sm:flex-1">
                  {rows.map((row) => (
                    <div key={row.uid} className="flex items-center gap-1">
                      {(["start", "end"] as const).map((edge) => (
                        <input
                          key={edge}
                          type="time"
                          aria-label={`${name}: ${t(`admin.${edge}`)}`}
                          value={row[edge]}
                          required
                          className={control}
                          onChange={(event) =>
                            periods.change(row.uid, { [edge]: event.target.value })
                          }
                        />
                      ))}
                      <Button
                        aria-label={t("settings.remove", {
                          name: `${name} ${row.start}–${row.end}`,
                        })}
                        onClick={() => periods.remove(row.uid)}
                      >
                        ✕
                      </Button>
                    </div>
                  ))}
                  {rows.length === 0 && <p className="py-1.5 text-muted">{t("admin.dayOff")}</p>}
                </div>
                <Button
                  aria-label={t("admin.addHours", { name })}
                  onClick={() => {
                    const last = rows.at(-1);
                    periods.add(
                      last && last.end !== "00:00"
                        ? { weekday, start: last.end, end: "00:00" }
                        : { weekday, start: "09:00", end: "17:00" },
                    );
                  }}
                >
                  +
                </Button>
              </div>
            );
          })}
        </div>
      </fieldset>
      <fieldset className="space-y-2">
        <legend className="mb-1 text-sm font-medium">{t("admin.holidays")}</legend>
        <ul className="flex flex-wrap gap-2 text-sm">
          {holidays.map((holiday) => (
            <li
              key={holiday}
              className="flex items-center gap-2 rounded border border-line py-0.5 pr-1 pl-2"
            >
              {formatDay(holiday)}
              <button
                type="button"
                aria-label={t("settings.remove", { name: formatDay(holiday) })}
                className="size-6 cursor-pointer"
                onClick={() => setHolidays(holidays.filter((other) => other !== holiday))}
              >
                ✕
              </button>
            </li>
          ))}
        </ul>
        <div className="flex items-end gap-2">
          <TextField
            label={t("admin.holiday")}
            type="date"
            value={day}
            onChange={(event) => setDay(event.target.value)}
          />
          <Button
            disabled={day === "" || holidays.includes(day)}
            onClick={() => {
              setHolidays([...holidays, day].sort());
              setDay("");
            }}
          >
            {t("common.add")}
          </Button>
        </div>
      </fieldset>
    </FormDialog>
  );
}

export function CalendarsPage() {
  const { t } = useTranslation();
  const [editing, setEditing] = useState<Calendar | "new" | null>(null);
  const [deleting, setDeleting] = useState<Calendar | null>(null);
  return (
    <ListPage
      title={t("admin.calendars")}
      hint={t("admin.calendarsHint")}
      add={t("admin.addCalendar")}
      onAdd={() => setEditing("new")}
    >
      <Loaded query={useQuery(calendarsQuery)}>
        {(calendars) => (
          <List items={calendars}>
            {(calendar) => (
              <Row
                key={calendar.id}
                title={calendar.name}
                detail={[
                  calendar.timezone,
                  calendar.holidays.length > 0 &&
                    t("admin.holidayCount", { count: calendar.holidays.length }),
                ]
                  .filter(Boolean)
                  .join(" · ")}
                actions={
                  <>
                    <Button
                      aria-label={t("admin.editName", { name: calendar.name })}
                      onClick={() => setEditing(calendar)}
                    >
                      {t("common.edit")}
                    </Button>
                    <Button
                      aria-label={t("common.deleteName", { name: calendar.name })}
                      onClick={() => setDeleting(calendar)}
                    >
                      {t("common.delete")}
                    </Button>
                  </>
                }
              />
            )}
          </List>
        )}
      </Loaded>
      {editing && (
        <CalendarDialog
          calendar={editing === "new" ? undefined : editing}
          onClose={() => setEditing(null)}
        />
      )}
      {deleting && (
        <DeleteDialog
          name={deleting.name}
          refresh={calendarsQuery.queryKey}
          conflict={t("admin.calendarInUse")}
          remove={() =>
            unwrap(
              api.DELETE("/api/v1/calendars/{calendar_id}", {
                params: { path: { calendar_id: deleting.id } },
              }),
            )
          }
          onClose={() => setDeleting(null)}
        />
      )}
    </ListPage>
  );
}
