import { queryOptions, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api, unwrap, usersQuery, type Schemas } from "../../api";
import { FormDialog, List, Row } from "../../components/lists";
import { Button, Loaded, SelectField, text, TextField } from "../../components/ui";
import { integrationsKey, type Connection } from "./queries";

type Person = Schemas["PersonOut"];

const peopleQuery = (connectionId: string, q: string) =>
  queryOptions({
    queryKey: [...integrationsKey, "people", connectionId, q],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/integrations/connections/{connection_id}/people", {
          params: { path: { connection_id: connectionId }, query: { q } },
        }),
      ),
    placeholderData: (previous) => previous,
  });

const USERS = 50;

function PersonDialog({ person, onClose }: { person: Person; onClose: () => void }) {
  const { t } = useTranslation();
  const [search, setSearch] = useState("");
  const [chosen, setChosen] = useState(person.is_chosen ? (person.user?.id ?? "") : "");
  const users = useQuery(usersQuery(search.trim(), USERS)).data ?? [];
  // Whoever is chosen must stay an option, whatever is searched for.
  const options =
    person.user && person.is_chosen && !users.some((user) => user.id === person.user?.id)
      ? [person.user, ...users]
      : users;
  return (
    <FormDialog
      title={t("integrations.people.who", { name: person.name })}
      refresh={integrationsKey}
      onClose={onClose}
      save={(form) =>
        unwrap(
          api.PUT("/api/v1/integrations/people/{person_id}", {
            params: { path: { person_id: person.id } },
            body: { user_id: text(form, "user") || null },
          }),
        )
      }
    >
      <TextField
        label={t("integrations.people.search")}
        type="search"
        value={search}
        onChange={(event) => setSearch(event.target.value)}
      />
      <SelectField
        label={t("integrations.people.user")}
        hint={t("integrations.people.hint")}
        name="user"
        value={options.some((user) => user.id === chosen) ? chosen : ""}
        onChange={(event) => setChosen(event.target.value)}
      >
        <option value="">{t("integrations.people.automatic")}</option>
        {options.map((user) => (
          <option key={user.id} value={user.id}>
            {user.name}
          </option>
        ))}
      </SelectField>
    </FormDialog>
  );
}

/** Who the people in the other system are here. */
export function PeopleTab({ connection }: { connection: Connection }) {
  const { t } = useTranslation();
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState<Person | null>(null);
  const people = useQuery(peopleQuery(connection.id, search.trim()));
  return (
    <div className="space-y-4">
      <p className="text-sm text-muted">{t("integrations.people.intro")}</p>
      <TextField
        label={t("common.search")}
        type="search"
        value={search}
        maxLength={200}
        onChange={(event) => setSearch(event.target.value)}
      />
      <Loaded query={people}>
        {(data) => (
          <List items={data}>
            {(person) => (
              <Row
                key={person.id}
                title={person.name}
                detail={person.email}
                actions={
                  <>
                    <span className={`text-sm ${person.user ? "" : "text-warning"}`}>
                      {person.user
                        ? t(
                            person.is_chosen
                              ? "integrations.people.chosen"
                              : "integrations.people.byEmail",
                            { name: person.user.name },
                          )
                        : t("integrations.people.unknown")}
                    </span>
                    <Button
                      aria-label={t("integrations.people.who", { name: person.name })}
                      onClick={() => setEditing(person)}
                    >
                      {t("common.edit")}
                    </Button>
                  </>
                }
              />
            )}
          </List>
        )}
      </Loaded>
      {editing && <PersonDialog person={editing} onClose={() => setEditing(null)} />}
    </div>
  );
}
