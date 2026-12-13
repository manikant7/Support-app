import type { TFunction } from "i18next";
import type { CustomField, ProjectConfig, Ref, Schemas } from "../../api";
import { categories, levels, priorities, type StatusCategory } from "../tickets/shared";

export type Rule = Schemas["RuleOut"];
export type RuleIn = Schemas["RuleIn"];
export type TriggerKind = Schemas["TriggerKind"];
export type Operator = Schemas["Operator"];
export type ActionKind = Schemas["ActionKind"];

export const triggerKinds: TriggerKind[] = [
  "created",
  "changed",
  "customer_reply",
  "staff_reply",
  "note",
  "in_category",
  "no_update",
];
export const actionKinds: ActionKind[] = [
  "status",
  "priority",
  "assignee",
  "team",
  "type",
  "field",
  "note",
  "reply",
  "email_assignee",
  "email_team",
];
const shared = ["type", "status", "priority", "impact", "urgency", "assignee", "team"] as const;
export const changedFields = ["title", "description", ...shared] as const;
export const conditionFields = [
  ...shared,
  "category",
  "customer_org",
  "title",
  "description",
  "origin",
] as const;
export type BuiltInField = (typeof conditionFields)[number];

export const isTimed = (kind: TriggerKind) => kind === "in_category" || kind === "no_update";
export const isEmail = (kind: ActionKind) => kind === "email_assignee" || kind === "email_team";
export const hasText = (kind: ActionKind) => isEmail(kind) || kind === "note" || kind === "reply";
export const needsValue = (operator: Operator) => operator !== "empty" && operator !== "not_empty";

export function operatorsFor(field: string): Operator[] {
  if (field === "title" || field === "description") return ["contains", "contains_not"];
  if (["type", "status", "category", "priority", "origin"].includes(field)) return ["is", "is_not"];
  return ["is", "is_not", "empty", "not_empty"];
}

// The rows of the editor. Everything that is typed or chosen is a string until it is saved.

interface Breakable {
  /** Whether it refers to something that does not exist any more, and has not been changed yet. */
  broken: boolean;
}

export interface TriggerRow extends Breakable {
  kind: TriggerKind;
  /** Empty for any field. */
  field: string;
  category: StatusCategory;
  hours: string;
}

export interface ConditionRow extends Breakable {
  field: string;
  operator: Operator;
  values: string[];
}

export interface ActionRow extends Breakable {
  kind: ActionKind;
  target: string;
  value: string;
  subject: string;
  text: string;
}

export interface RuleRows {
  triggers: TriggerRow[];
  conditions: ConditionRow[];
  actions: ActionRow[];
}

export const newTrigger: TriggerRow = {
  kind: "created",
  field: "",
  category: "waiting",
  hours: "24",
  broken: false,
};
export const newCondition: ConditionRow = {
  field: "type",
  operator: "is",
  values: [],
  broken: false,
};
export const newAction: ActionRow = {
  kind: "status",
  target: "",
  value: "",
  subject: "",
  text: "",
  broken: false,
};

const toText = (value: unknown) =>
  typeof value === "string" || typeof value === "number" || typeof value === "boolean"
    ? String(value)
    : "";

export function toRows(rule: Rule): RuleRows {
  const isBroken = (part: string, index: number) =>
    rule.problems.some((problem) => problem.part === part && problem.index === index);
  return {
    triggers: rule.triggers.map((trigger, index) => ({
      kind: trigger.kind,
      field: trigger.field ?? "",
      category: trigger.category ?? newTrigger.category,
      hours: toText(trigger.hours) || newTrigger.hours,
      broken: isBroken("triggers", index),
    })),
    conditions: rule.conditions.map((condition, index) => ({
      field: condition.field,
      operator: condition.operator,
      values: (condition.values ?? []).map(toText),
      broken: isBroken("conditions", index),
    })),
    actions: rule.actions.map((action, index) => ({
      kind: action.kind,
      target: action.target ?? "",
      value: toText(action.value),
      subject: action.subject ?? "",
      text: action.text ?? "",
      broken: isBroken("actions", index),
    })),
  };
}

/** Undefined for built-in fields, and for those that were deleted. */
export const customField = (config: ProjectConfig, name: string): CustomField | undefined =>
  config.fields.find((field) => `custom:${field.id}` === name);

function toJson(field: CustomField | undefined, text: string): string | number | boolean | null {
  const value = text.trim();
  if (value === "") return null;
  if (field?.type === "number") return Number(value);
  if (field?.type === "checkbox") return value === "true";
  return value;
}

export function fromRows(
  config: ProjectConfig,
  { triggers, conditions, actions }: RuleRows,
): Pick<RuleIn, "triggers" | "conditions" | "actions"> {
  return {
    triggers: triggers.map(({ kind, field, category, hours }) => ({
      kind,
      field: kind === "changed" ? field || null : null,
      category: kind === "in_category" ? category : null,
      hours: isTimed(kind) ? Number(hours) : null,
    })),
    conditions: conditions.map(({ field, operator, values }) => ({
      field,
      operator,
      values: needsValue(operator)
        ? values
            .map((value) => toJson(customField(config, field), value))
            .filter((value) => value !== null)
        : [],
    })),
    actions: actions.map(({ kind, target, value, subject, text }) => ({
      kind,
      target: target || null,
      value: toJson(kind === "field" ? customField(config, `custom:${target}`) : undefined, value),
      subject: isEmail(kind) ? subject : null,
      text: hasText(kind) ? text : null,
    })),
  };
}

// Names

export interface Choice {
  value: string;
  label: string;
}

export interface Names {
  config: ProjectConfig;
  teams: Ref[];
  orgs: Ref[];
}

const fromRefs = (rows: Ref[]): Choice[] =>
  rows.map(({ id, name }) => ({ value: id, label: name }));

/** What a field can be, or null if anything can be typed in. */
export function choicesFor(
  t: TFunction,
  { config, teams, orgs }: Names,
  field: string,
): Choice[] | null {
  switch (field) {
    case "type":
      return fromRefs(config.types);
    case "status":
      return fromRefs(config.workflow.statuses);
    case "category":
      return categories.map((value) => ({ value, label: t(`categories.${value}`) }));
    case "priority":
      return priorities.map((value) => ({ value, label: t(`priorities.${value}`) }));
    case "impact":
    case "urgency":
      return levels.map((value) => ({ value, label: t(`levels.${value}`) }));
    case "assignee":
      return fromRefs(config.staff);
    case "team":
      return fromRefs(teams);
    case "customer_org":
      return fromRefs(orgs);
    case "origin":
      return (["person", "email", "sync"] as const).map((value) => ({
        value,
        label: t(`automation.origins.${value}`),
      }));
  }
  const custom = customField(config, field);
  if (custom?.type === "select") {
    return custom.options.map((option) => ({ value: option, label: option }));
  }
  if (custom?.type !== "checkbox") return null;
  return [
    { value: "true", label: t("common.yes") },
    { value: "false", label: t("common.no") },
  ];
}

export function fieldName(t: TFunction, config: ProjectConfig, field: string): string {
  const builtIn = conditionFields.find((name) => name === field);
  if (builtIn) return t(`automation.fields.${builtIn}`);
  return customField(config, field)?.name ?? t("automation.gone");
}

const isId = (value: string) => /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(value);

/** Also for what can no longer be chosen. */
export function valueName(t: TFunction, choices: Choice[] | null, value: string): string {
  if (!choices) return value;
  const found = choices.find((choice) => choice.value === value);
  if (found) return found.label;
  return isId(value) ? t("automation.gone") : `${value} (${t("automation.gone")})`;
}

export function describeTrigger(
  t: TFunction,
  config: ProjectConfig,
  { kind, field, category, hours }: Schemas["Trigger"],
): string {
  if (kind === "changed" && field) {
    return t("automation.summaries.changed", { field: fieldName(t, config, field) });
  }
  if (kind === "in_category" && category) {
    const name = t(`categories.${category}`);
    return t("automation.summaries.in_category", { category: name, count: hours ?? 0 });
  }
  if (kind === "no_update") return t("automation.summaries.no_update", { count: hours ?? 0 });
  return t(`automation.triggerKinds.${kind}`);
}

export function describeCondition(
  t: TFunction,
  names: Names,
  { field, operator, values = [] }: Schemas["Condition"],
): string {
  const choices = choicesFor(t, names, field);
  const what = values
    .map((value) => valueName(t, choices, String(value)))
    .join(` ${t("automation.or")} `);
  return `${fieldName(t, names.config, field)} ${t(`automation.operators.${operator}`)} ${what}`.trim();
}

export function describeAction(
  t: TFunction,
  names: Names,
  { kind, target, value }: Schemas["Action"],
): string {
  const label = t(`automation.actionKinds.${kind}`);
  if (kind === "note" || kind === "reply" || kind === "email_assignee") return label;
  const isField = kind === "field";
  const field = isField ? `custom:${target}` : kind === "email_team" ? "team" : kind;
  const chosen = isField || kind === "priority" ? toText(value) : (target ?? "");
  const name = chosen ? valueName(t, choicesFor(t, names, field), chosen) : t("common.none");
  return isField ? `${fieldName(t, names.config, field)}: ${name}` : `${label}: ${name}`;
}
