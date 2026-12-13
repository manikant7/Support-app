/** What a mapping can be, without its looks. */

import type { Direction, LocalField, Mapping, MappingInfo, RemoteField } from "./queries";

type Choices = LocalField["choices"];

/** Which ways values really take: as far as the link, the mapping and the remote field allow. */
export const ways = (link: Direction, mapping: Direction, remote: RemoteField | undefined) => ({
  incoming: link !== "out" && mapping !== "out",
  outgoing: link !== "in" && mapping !== "in" && (remote?.writable ?? true),
});

/** Remote fields of a fitting kind that no other mapping uses. */
export const fittingFields = (
  local: LocalField,
  mappings: Mapping[],
  remoteFields: RemoteField[],
) =>
  remoteFields.filter(
    (remote) =>
      local.kinds.includes(remote.kind) &&
      !mappings.some((other) => other.local_field !== local.id && other.remote_field === remote.id),
  );

const pairsByName = (from: Choices, to: Choices) =>
  Object.fromEntries(
    from.flatMap((choice) => {
      const same = to.find((other) => other.name.toLowerCase() === choice.name.toLowerCase());
      return same ? [[choice.id, same.id]] : [];
    }),
  );

/** A mapping to another remote field. Values with the same name belong together. */
export const mapTo = (local: LocalField, remote: RemoteField, before?: Mapping): Mapping => ({
  local_field: local.id,
  remote_field: remote.id,
  direction: remote.writable ? (before?.direction ?? "both") : "in",
  conflict: before?.conflict ?? "newest",
  to_local: pairsByName(remote.choices, local.choices),
  to_remote: pairsByName(local.choices, remote.choices),
});

const keepKnown = (pairs: Record<string, string> | undefined, from: Choices, to: Choices) =>
  Object.fromEntries(
    Object.entries(pairs ?? {}).filter(
      ([key, value]) =>
        from.some((choice) => choice.id === key) && to.some((choice) => choice.id === value),
    ),
  );

/** Without values that were removed on either side since. The server would refuse them. */
export function withoutOldValues(mapping: Mapping, info: MappingInfo): Mapping {
  const ours = info.local_fields.find((field) => field.id === mapping.local_field)?.choices ?? [];
  const theirs =
    info.remote_fields.find((field) => field.id === mapping.remote_field)?.choices ?? [];
  return {
    ...mapping,
    to_local: keepKnown(mapping.to_local, theirs, ours),
    to_remote: keepKnown(mapping.to_remote, ours, theirs),
  };
}
