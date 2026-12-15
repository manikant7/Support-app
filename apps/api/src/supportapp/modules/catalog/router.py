from uuid import UUID

from fastapi import APIRouter, status

from supportapp.core.db import SessionDep
from supportapp.modules.catalog import service
from supportapp.modules.catalog.models import CatalogItem
from supportapp.modules.catalog.schemas import (
    CatalogItemAdmin,
    CatalogItemIn,
    CatalogItemOut,
    RequestIn,
    RequestOut,
)
from supportapp.modules.identity.access import CurrentUser, Manager
from supportapp.modules.projects.schemas import CustomFieldOut
from supportapp.modules.projects.service import get_project

router = APIRouter(tags=["catalogue"])


@router.get("/catalog")
async def list_catalog(user: CurrentUser, session: SessionDep) -> list[CatalogItemOut]:
    """What you can ask for, in all projects you can see."""
    return [
        CatalogItemOut(
            id=item.id,
            project=item.project.key,
            name=item.name,
            category=item.category,
            summary=item.summary,
            instructions=item.instructions,
            fields=[CustomFieldOut.model_validate(field) for field in fields],
        )
        for item, fields in await service.list_available(session, user)
    ]


@router.post("/catalog/{item_id}/requests", status_code=status.HTTP_201_CREATED)
async def submit_request(
    item_id: UUID, body: RequestIn, user: CurrentUser, session: SessionDep
) -> RequestOut:
    """Creates a ticket with you as its requester."""
    ticket = await service.submit_request(session, user, item_id, body)
    return RequestOut(key=ticket.key)


def _show(item: CatalogItem) -> CatalogItemAdmin:
    return CatalogItemAdmin.model_validate(item, from_attributes=True)


@router.get("/projects/{key}/catalog")
async def list_catalog_items(
    key: str, user: Manager, session: SessionDep
) -> list[CatalogItemAdmin]:
    """Includes inactive items."""
    project = await get_project(session, user, key)
    return [_show(item) for item in await service.list_items(session, project)]


@router.post("/projects/{key}/catalog", status_code=status.HTTP_201_CREATED)
async def create_catalog_item(
    key: str, body: CatalogItemIn, user: Manager, session: SessionDep
) -> CatalogItemAdmin:
    project = await get_project(session, user, key)
    return _show(await service.save_item(session, CatalogItem(project_id=project.id), body))


@router.put("/catalog/{item_id}")
async def replace_catalog_item(
    item_id: UUID, body: CatalogItemIn, user: Manager, session: SessionDep
) -> CatalogItemAdmin:
    item = await service.get_item(session, user, item_id)
    return _show(await service.save_item(session, item, body))


@router.delete("/catalog/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_catalog_item(item_id: UUID, user: Manager, session: SessionDep) -> None:
    """Tickets that were created with it stay."""
    await session.delete(await service.get_item(session, user, item_id))
