"""How work in a project is organised: statuses, ticket types and custom fields."""

from collections.abc import Iterable, Mapping
from datetime import date
from math import isfinite
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from supportapp.core.db import conflict_if_in_use
from supportapp.modules.identity.models import User
from supportapp.modules.projects.models import (
    CustomField,
    FieldType,
    Project,
    Status,
    StatusCategory,
    TicketType,
)
from supportapp.modules.projects.schemas import (
    CustomFieldIn,
    StatusIn,
    TicketTypeIn,
    WorkflowIn,
    WorkflowOut,
    WorkflowStatusOut,
)

MAX_TEXT_VALUE = 2000

DEFAULT_STATUSES = [
    ("New", StatusCategory.NEW),
    ("Open", StatusCategory.OPEN),
    ("Waiting", StatusCategory.WAITING),
    ("Resolved", StatusCategory.RESOLVED),
    ("Closed", StatusCategory.CLOSED),
]
DEFAULT_TYPES = ["Request", "Incident"]


def _unprocessable(message: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, message)


async def add_defaults(session: AsyncSession, project: Project) -> None:
    for position, (name, category) in enumerate(DEFAULT_STATUSES):
        session.add(
            Status(project_id=project.id, name=name, category=category, position=position, next=[])
        )
    for position, name in enumerate(DEFAULT_TYPES):
        session.add(TicketType(project_id=project.id, name=name, position=position))
    await session.flush()


async def _replace[Row: (Status, TicketType, CustomField)](
    session: AsyncSession,
    model: type[Row],
    project: Project,
    existing: list[Row],
    wanted: Iterable[StatusIn | TicketTypeIn | CustomFieldIn],
    fixed: str | None,
) -> list[Row]:
    """Make the rows match `wanted`, in its order. The field `fixed` cannot change."""
    by_id = {row.id: row for row in existing}
    rows: list[Row] = []
    for position, item in enumerate(wanted):
        values = item.model_dump(exclude={"id", "next"})
        if item.id is None:
            row = model(project_id=project.id, **values)
            session.add(row)
        else:
            # Taken out, so that the same ID twice is an error too.
            found = by_id.pop(item.id, None)
            if found is None:
                raise _unprocessable("no such entry in this project")
            row = found
            if fixed and getattr(row, fixed) != values[fixed]:
                raise _unprocessable(f"the {fixed} of an existing entry cannot be changed")
            for field, value in values.items():
                setattr(row, field, value)
        row.position = position
        rows.append(row)
    async with conflict_if_in_use(session, "there are still tickets or forms using this"):
        for unwanted in by_id.values():
            await session.delete(unwanted)
    return rows


# Statuses


async def list_statuses(session: AsyncSession, project_id: UUID) -> list[Status]:
    statement = (
        select(Status)
        .where(Status.project_id == project_id)
        .order_by(Status.position)
        .options(selectinload(Status.next))
    )
    return list(await session.scalars(statement))


async def first_status(session: AsyncSession, project_id: UUID, category: StatusCategory) -> Status:
    """Every workflow has one for NEW and OPEN."""
    return (
        await session.scalars(
            select(Status)
            .where(Status.project_id == project_id, Status.category == category)
            .order_by(Status.position)
            .limit(1)
        )
    ).one()


async def choose_status(
    session: AsyncSession, actor: User, project: Project, current: Status, status_id: UUID
) -> Status:
    """The status a ticket is to get, if the workflow allows it. The application itself is not bound
    by the order of steps."""
    if status_id == current.id:
        return current
    statuses = {row.id: row for row in await list_statuses(session, project.id)}
    wanted = statuses.get(status_id)
    if wanted is None:
        raise _unprocessable("no such status in this project")
    restricted = project.restrict_transitions and not actor.is_system
    if restricted and wanted not in statuses[current.id].next:
        raise _unprocessable("the workflow does not allow this change of status")
    return wanted


async def get_workflow(session: AsyncSession, project: Project) -> WorkflowOut:
    statuses = await list_statuses(session, project.id)
    return WorkflowOut(
        restrict_transitions=project.restrict_transitions,
        statuses=[
            WorkflowStatusOut(
                id=row.id,
                name=row.name,
                category=row.category,
                next=[target.id for target in sorted(row.next, key=lambda s: s.position)],
            )
            for row in statuses
        ],
    )


async def replace_workflow(session: AsyncSession, project: Project, data: WorkflowIn) -> None:
    """`project` must have been read with a lock."""
    existing = await list_statuses(session, project.id)
    rows = await _replace(session, Status, project, existing, data.statuses, "category")
    project.restrict_transitions = data.restrict_transitions
    # New statuses have no `next` yet, and others may still list one that was deleted.
    for row in rows:
        session.expire(row, ["next"])
    await list_statuses(session, project.id)
    for index, (row, item) in enumerate(zip(rows, data.statuses, strict=True)):
        targets = set(item.next) - {index} if data.restrict_transitions else set()
        row.next = [rows[target] for target in sorted(targets)]
    await session.flush()


# Ticket types


async def list_types(session: AsyncSession, project_id: UUID) -> list[TicketType]:
    statement = (
        select(TicketType).where(TicketType.project_id == project_id).order_by(TicketType.position)
    )
    return list(await session.scalars(statement))


async def choose_type(session: AsyncSession, project_id: UUID, type_id: UUID | None) -> TicketType:
    """The project's default if there is no ID."""
    for row in await list_types(session, project_id):
        if type_id in (None, row.id):
            return row
    raise _unprocessable("no such ticket type in this project")


async def replace_types(
    session: AsyncSession, project: Project, types: list[TicketTypeIn]
) -> list[TicketType]:
    """`project` must have been read with a lock."""
    existing = await list_types(session, project.id)
    return await _replace(session, TicketType, project, existing, types, None)


# Custom fields


async def list_fields(
    session: AsyncSession, project_id: UUID, *, customer: bool = False
) -> list[CustomField]:
    """With `customer`, only the fields that customers can see."""
    statement = (
        select(CustomField)
        .where(CustomField.project_id == project_id)
        .order_by(CustomField.position)
    )
    if customer:
        statement = statement.where(CustomField.customer_visible)
    return list(await session.scalars(statement))


async def replace_fields(
    session: AsyncSession, project: Project, fields: list[CustomFieldIn]
) -> list[CustomField]:
    """`project` must have been read with a lock."""
    existing = await list_fields(session, project.id)
    return await _replace(session, CustomField, project, existing, fields, "type")


def _clean_value(field: CustomField, value: JsonValue) -> JsonValue:
    """The value to store, or None if it is empty."""
    if isinstance(value, str):
        value = value.strip()
    if value is None or value == "":
        return None
    match field.type:
        case FieldType.CHECKBOX if isinstance(value, bool):
            return value
        case FieldType.NUMBER if isinstance(value, int | float) and not isinstance(value, bool):
            if isfinite(value):
                return value
        case FieldType.TEXT if isinstance(value, str) and "\x00" not in value:
            if len(value) <= MAX_TEXT_VALUE:
                return value
        case FieldType.SELECT if value in field.options:
            return value
        case FieldType.DATE if isinstance(value, str):
            try:
                return date.fromisoformat(value).isoformat()
            except ValueError:
                pass
    raise _unprocessable(f"{field.name}: not a valid value")


def check_values(
    fields: Iterable[CustomField], values: Mapping[UUID, JsonValue], *, complete: bool
) -> dict[CustomField, Any]:
    """Check values for a form that shows `fields`. With `complete`, every required field must
    have one. Without it, only the given ones are checked."""
    by_id = {field.id: field for field in fields}
    if not values.keys() <= by_id.keys():
        raise _unprocessable("no such field in this form")
    result = {}
    for field in by_id.values():
        if field.id not in values and not complete:
            continue
        value = _clean_value(field, values.get(field.id))
        if value is None and field.required:
            raise _unprocessable(f"{field.name}: a value is required")
        result[field] = value
    return result
