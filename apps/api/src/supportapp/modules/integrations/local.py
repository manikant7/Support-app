"""Our side of the synchronisation: people, and reading and changing tickets here."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.modules.identity.models import Team, User
from supportapp.modules.identity.service import system_user
from supportapp.modules.integrations.models import Connection, ExternalPerson, ProjectLink
from supportapp.modules.integrations.values import (
    ASSIGNEE,
    CUSTOM,
    DESCRIPTION,
    IMPACT,
    PRIORITY,
    STATUS,
    TEAM,
    TYPE,
    URGENCY,
    CannotTranslateError,
    Rule,
    Value,
)
from supportapp.modules.projects.access import works_in
from supportapp.modules.projects.models import (
    CustomField,
    FieldType,
    Priority,
    Status,
    TicketType,
)
from supportapp.modules.projects.workflow import (
    check_values,
    list_fields,
    list_statuses,
    list_types,
)
from supportapp.modules.tickets.models import HistoryEntry, Level, Ticket
from supportapp.modules.tickets.schemas import TicketUpdate
from supportapp.modules.tickets.service import update_ticket
from supportapp_connectors import FieldKind, RemotePerson


async def connection_user(session: AsyncSession, connection: Connection) -> User:
    """Under whose name things happen that come from the remote system."""
    user = await system_user(session, f"connection-{connection.id}", connection.name)
    user.name = connection.name  # It may have been renamed.
    return user


CHOICES = {STATUS, TYPE, PRIORITY, IMPACT, URGENCY, TEAM}

# People


async def remember_people(
    session: AsyncSession, connection_id: UUID, people: Iterable[RemotePerson]
) -> None:
    """In a transaction of its own, because other tickets mention the same people."""
    by_id = {person.id: person for person in people if person.id and len(person.id) <= 255}
    for person in sorted(by_id.values(), key=lambda person: person.id):
        statement = insert(ExternalPerson).values(
            connection_id=connection_id,
            remote_id=person.id,
            name=_clean_name(person.name) or person.id[:200],
            email=(person.email or "").strip().lower()[:320] or None,
        )
        new = statement.excluded
        # A system that hides addresses sometimes must not make us forget one.
        email = func.coalesce(new.email, ExternalPerson.email)
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[ExternalPerson.connection_id, ExternalPerson.remote_id],
                set_={"name": new.name, "email": email},
                where=or_(
                    ExternalPerson.name.is_distinct_from(new.name),
                    ExternalPerson.email.is_distinct_from(email),
                ),
            )
        )


def _clean_name(name: str) -> str:
    return " ".join(name.replace("\x00", "").split())[:200]


@dataclass
class People:
    """Who is who, for the people that one ticket mentions."""

    users: dict[str, User] = field(default_factory=dict)
    """By the ID of the remote person. Only those with an account here."""
    remote_ids: dict[str, str] = field(default_factory=dict)
    """By the ID of the user."""
    assignable: set[str] = field(default_factory=set)
    """IDs of users who may work in the project."""

    def find_user(self, remote_id: str) -> str | None:
        user = self.users.get(remote_id)
        return str(user.id) if user else None

    def find_assignee(self, remote_id: str) -> str | None:
        user_id = self.find_user(remote_id)
        return user_id if user_id in self.assignable else None


async def load_people(
    session: AsyncSession,
    connection_id: UUID,
    project_id: UUID,
    *,
    remote_ids: Iterable[str],
    users: Iterable[User],
) -> People:
    users = list(users)
    rows = list(
        await session.scalars(
            select(ExternalPerson).where(
                ExternalPerson.connection_id == connection_id,
                or_(
                    ExternalPerson.remote_id.in_(list(remote_ids)),
                    ExternalPerson.user_id.in_([user.id for user in users]),
                    ExternalPerson.email.in_([user.email for user in users]),
                ),
            )
        )
    )
    emails = [row.email for row in rows if row.email and row.user_id is None]
    chosen = [row.user_id for row in rows if row.user_id]
    found = list(
        await session.scalars(
            select(User).where(~User.is_system, or_(User.email.in_(emails), User.id.in_(chosen)))
        )
    )
    by_email = {user.email: user for user in found}
    by_id = {user.id: user for user in found}
    people = People()
    # What an administrator has chosen comes first.
    for row in sorted(rows, key=lambda row: (row.user_id is None, row.remote_id)):
        user = by_id.get(row.user_id) if row.user_id else by_email.get(row.email or "")
        if user is not None:
            people.users[row.remote_id] = user
            people.remote_ids.setdefault(str(user.id), row.remote_id)
    staff = await session.scalars(
        select(User.id).where(
            User.id.in_([user.id for user in found]), User.is_active, works_in(project_id)
        )
    )
    people.assignable = {str(user_id) for user_id in staff}
    return people


# Tickets


@dataclass
class Desk:
    """What values the project's tickets can have."""

    statuses: list[Status]
    types: list[TicketType]
    fields: dict[str, CustomField]
    """By the name of the local field."""
    teams: dict[str, Team]

    def choices(self, local_field: str) -> dict[str, str]:
        """Names by value."""
        match local_field:
            case "status":
                return {str(row.id): row.name for row in self.statuses}
            case "type":
                return {str(row.id): row.name for row in self.types}
            case "priority":
                return {priority.value: priority.value.capitalize() for priority in Priority}
            case "impact" | "urgency":
                return {level.value: level.value.capitalize() for level in Level}
            case "team":
                return {key: team.name for key, team in self.teams.items()}
            case _:
                custom = self.fields.get(local_field)
                return {option: option for option in custom.options} if custom else {}

    def check(self, rule: Rule, value: Value) -> None:
        """Whether a ticket can have this value, so that nothing fails half-way."""
        if rule.field in self.fields:
            custom = self.fields[rule.field]
            try:
                check_values([custom], {custom.id: value}, complete=False)
            except HTTPException as error:
                raise CannotTranslateError(str(error.detail)) from error
        elif rule.field in CHOICES and value not in (None, *self.choices(rule.field)):
            raise CannotTranslateError("the mapped value no longer exists here")


async def load_desk(session: AsyncSession, project_id: UUID) -> Desk:
    fields = await list_fields(session, project_id)
    teams = await session.scalars(select(Team).order_by(Team.name))
    return Desk(
        statuses=await list_statuses(session, project_id),
        types=await list_types(session, project_id),
        fields={f"{CUSTOM}{row.id}": row for row in fields},
        teams={str(team.id): team for team in teams},
    )


def load_rules(link: ProjectLink, desk: Desk) -> list[Rule]:
    """`link` with its mappings. Leaves out fields that have been deleted."""
    remote_fields = {row["id"]: row for row in link.remote_fields}
    rules = []
    for mapping in link.mappings:
        remote = remote_fields.get(mapping.remote_field)
        custom = desk.fields.get(mapping.local_field)
        if remote is None or (mapping.local_field.startswith(CUSTOM) and custom is None):
            continue
        rules.append(
            Rule(
                field=mapping.local_field,
                label=custom.name if custom else mapping.local_field.capitalize(),
                remote_field=mapping.remote_field,
                kind=FieldKind(remote["kind"]),
                custom_type=custom.type if custom else None,
                incoming=link.direction.incoming and mapping.direction.incoming,
                outgoing=link.direction.outgoing
                and mapping.direction.outgoing
                and remote["writable"],
                conflict=mapping.conflict,
                to_local=mapping.to_local,
                to_remote=mapping.to_remote,
                choice_names={choice["id"]: choice["name"] for choice in remote["choices"]},
            )
        )
    return rules


def local_value(ticket: Ticket, rule: Rule) -> Value:
    def text(value: UUID | None) -> str | None:
        return None if value is None else str(value)

    match rule.field:
        case "title":
            return ticket.title
        case "description":
            return ticket.description or None
        case "status":
            return text(ticket.status.id)
        case "priority":
            return ticket.priority.value
        case "impact":
            return ticket.impact.value if ticket.impact else None
        case "urgency":
            return ticket.urgency.value if ticket.urgency else None
        case "type":
            return text(ticket.type.id)
        case "assignee":
            return text(ticket.assignee.id if ticket.assignee else None)
        case "team":
            return text(ticket.team.id if ticket.team else None)
        case "requester":
            return text(ticket.requester.id)
    value: Any = ticket.custom_fields.get(rule.field.removeprefix(CUSTOM))
    return bool(value) if rule.custom_type is FieldType.CHECKBOX else value


def describe_value(ticket: Ticket, desk: Desk, rule: Rule, value: Value) -> str:
    """As people read it. Only for values that the ticket has."""
    if value is None:
        return ""
    if rule.field == ASSIGNEE:
        return ticket.assignee.name if ticket.assignee else ""
    return desk.choices(rule.field).get(str(value), str(value))


def _impact_decides(ticket: Ticket, values: Mapping[str, Value]) -> bool:
    """Whether the priority follows from impact and urgency once these values are set."""
    impact, urgency = values.get(IMPACT, ticket.impact), values.get(URGENCY, ticket.urgency)
    return impact is not None and urgency is not None


_UPDATE_NAMES = {STATUS: "status_id", TYPE: "type_id", ASSIGNEE: "assignee_id", TEAM: "team_id"}


async def change_ticket(
    session: AsyncSession, actor: User, ticket: Ticket, values: Mapping[str, Value]
) -> None:
    """`ticket` must have been read with a lock, and the values have been checked."""
    if not values:
        return
    if values.keys() & {IMPACT, URGENCY} and _impact_decides(ticket, values):
        values = {name: value for name, value in values.items() if name != PRIORITY}
    data: dict[str, Any] = {"version": ticket.version}
    custom = {}
    for name, value in values.items():
        if name.startswith(CUSTOM):
            custom[name.removeprefix(CUSTOM)] = value
        elif name == DESCRIPTION:
            data[name] = value or ""
        else:
            data[_UPDATE_NAMES.get(name, name)] = value
    if custom:
        data["custom_fields"] = custom
    await update_ticket(session, actor, ticket, TicketUpdate.model_validate(data))


async def last_changed(session: AsyncSession, ticket: Ticket, rule: Rule) -> datetime:
    """When a field was last changed here."""
    name = f"custom:{rule.label}" if rule.field.startswith(CUSTOM) else rule.field
    found = await session.scalar(
        select(func.max(HistoryEntry.created_at)).where(
            HistoryEntry.ticket_id == ticket.id,
            HistoryEntry.changes.contains([{"field": name}]),
        )
    )
    return found or ticket.created_at
