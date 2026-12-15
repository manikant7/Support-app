/** Reads the JSON schema of a connector's settings. */

import type { Connection, Connector } from "./queries";

export type ConfigField = { name: string; title: string; hint?: string; required: boolean } & (
  | { kind: "text" | "secret" | "boolean"; initial: unknown }
  | { kind: "number"; initial: unknown; min?: number; max?: number; step: number | "any" }
  | { kind: "select"; initial: unknown; options: string[] }
);

interface Schema {
  $ref?: string;
  $defs?: Record<string, Schema>;
  type?: string;
  title?: string;
  description?: string;
  default?: unknown;
  enum?: unknown[];
  const?: unknown;
  anyOf?: Schema[];
  allOf?: Schema[];
  minimum?: number;
  maximum?: number;
  properties?: Record<string, Schema>;
  required?: string[];
}

/** Follows references and leaves out "or nothing", which is the same as an empty field here. */
function resolve(schema: Schema, root: Schema): Schema {
  const name = schema.$ref?.split("/").at(-1);
  const referred = name ? root.$defs?.[name] : undefined;
  const option = schema.anyOf?.find((item) => item.type !== "null") ?? schema.allOf?.[0];
  if (!referred && !option) return schema;
  // What is said about the field itself counts more, such as its title.
  return { ...resolve(referred ?? option ?? {}, root), ...withoutReferences(schema) };
}

function withoutReferences(schema: Schema): Schema {
  const copy = { ...schema };
  delete copy.$ref;
  delete copy.anyOf;
  delete copy.allOf;
  return copy;
}

export function readFields(connector: Connector): ConfigField[] {
  const root = connector.config_schema as Schema;
  return Object.entries(root.properties ?? {}).map(([name, property]) => {
    const schema = resolve(property, root);
    const common = {
      name,
      title: schema.title ?? name,
      hint: schema.description,
      required: root.required?.includes(name) ?? false,
      initial: schema.default,
    };
    if (connector.secret_fields.includes(name)) {
      return { ...common, kind: "secret", initial: undefined };
    }
    if (schema.enum) return { ...common, kind: "select", options: schema.enum.map(String) };
    if (schema.type === "boolean") return { ...common, kind: "boolean" };
    if (schema.type === "integer" || schema.type === "number") {
      const step = schema.type === "integer" ? 1 : "any";
      return { ...common, kind: "number", min: schema.minimum, max: schema.maximum, step };
    }
    return { ...common, kind: "text" };
  });
}

type Config = Connection["config"];

/** What was entered. Empty fields are left out, so a secret that nobody entered stays as it is. */
export function readConfig(form: FormData, fields: ConfigField[]): Config {
  const config: Config = {};
  for (const field of fields) {
    const value = form.get(`config.${field.name}`);
    if (field.kind === "boolean") config[field.name] = value !== null;
    else if (typeof value === "string" && value !== "") {
      config[field.name] = field.kind === "number" ? Number(value) : value;
    }
  }
  return config;
}

export const clearedSecrets = (form: FormData, fields: ConfigField[]) =>
  fields.filter((field) => form.get(`clear.${field.name}`) !== null).map((field) => field.name);
