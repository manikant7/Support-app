from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager

from supportapp.modules.catalog.models import CatalogItem
from supportapp.modules.catalog.schemas import CatalogItemIn, RequestIn
from supportapp.modules.identity.models import Team, User
from supportapp.modules.projects.access import in_visible_project
from supportapp.modules.projects.models import CustomField, Project
from supportapp.modules.projects.workflow import choose_type, list_fields
from supportapp.modules.tickets.models import Ticket
from supportapp.modules.tickets.service import open_ticket


async def list_available(
    session: AsyncSession, user: User, item_id: UUID | None = None
) -> list[tuple[CatalogItem, list[CustomField]]]:
    """What the user can ask for, with the fields of each form. `item_id` limits it to one."""
    statement = (
        select(CatalogItem)
        .join(CatalogItem.project)
        .where(
            CatalogItem.is_active,
            ~Project.is_archived,
            in_visible_project(user, CatalogItem.project_id),
        )
        .order_by(CatalogItem.category, CatalogItem.name)
        .options(contains_eager(CatalogItem.project))
    )
    if item_id:
        statement = statement.where(CatalogItem.id == item_id)
    items = list(await session.scalars(statement))
    project_ids = {item.project_id for item in items}
    fields = await session.scalars(
        select(CustomField).where(CustomField.project_id.in_(project_ids))
    )
    by_id = {str(field.id): field for field in fields}
    return [(item, [by_id[key] for key in item.field_ids if key in by_id]) for item in items]


async def submit_request(
    session: AsyncSession, actor: User, item_id: UUID, data: RequestIn
) -> Ticket:
    available = await list_available(session, actor, item_id)
    if not available:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such catalogue item")
    [(item, fields)] = available
    return await open_ticket(
        session,
        actor,
        item.project,
        title=data.title,
        description=data.description,
        type_id=item.type_id,
        priority=item.priority,
        form=fields,
        values=data.custom_fields,
        requester=actor,
        team_id=item.team_id,
    )


# Administration


async def list_items(session: AsyncSession, project: Project) -> list[CatalogItem]:
    statement = (
        select(CatalogItem)
        .where(CatalogItem.project_id == project.id)
        .order_by(CatalogItem.category, CatalogItem.name)
    )
    return list(await session.scalars(statement))


async def get_item(session: AsyncSession, user: User, item_id: UUID) -> CatalogItem:
    item = await session.scalar(
        select(CatalogItem).where(
            CatalogItem.id == item_id, in_visible_project(user, CatalogItem.project_id)
        )
    )
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such catalogue item")
    return item


async def save_item(session: AsyncSession, item: CatalogItem, data: CatalogItemIn) -> CatalogItem:
    """`item` is new or existing, and belongs to a project."""
    await choose_type(session, item.project_id, data.type_id)
    if data.team_id and await session.get(Team, data.team_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such team")
    known = {field.id for field in await list_fields(session, item.project_id)}
    if not set(data.field_ids) <= known or len(set(data.field_ids)) < len(data.field_ids):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "fields must be different ones of the project"
        )
    for field, value in data.model_dump(exclude={"field_ids"}).items():
        setattr(item, field, value)
    item.field_ids = [str(field_id) for field_id in data.field_ids]
    session.add(item)
    await session.flush()
    return item
