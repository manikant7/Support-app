from uuid import UUID

from fastapi import APIRouter, status

from supportapp.core.db import SessionDep
from supportapp.modules.identity.access import Manager
from supportapp.modules.projects.service import get_project
from supportapp.modules.sla import service
from supportapp.modules.sla.schemas import CalendarIn, CalendarOut, SlaPoliciesIn, SlaPolicyOut

router = APIRouter(tags=["service levels"])


@router.get("/calendars")
async def list_calendars(_: Manager, session: SessionDep) -> list[CalendarOut]:
    return [CalendarOut.model_validate(row) for row in await service.list_calendars(session)]


@router.post("/calendars", status_code=status.HTTP_201_CREATED)
async def create_calendar(body: CalendarIn, _: Manager, session: SessionDep) -> CalendarOut:
    return CalendarOut.model_validate(await service.save_calendar(session, body))


@router.put("/calendars/{calendar_id}")
async def replace_calendar(
    calendar_id: UUID, body: CalendarIn, _: Manager, session: SessionDep
) -> CalendarOut:
    """Also updates when existing tickets are due."""
    return CalendarOut.model_validate(await service.save_calendar(session, body, calendar_id))


@router.delete("/calendars/{calendar_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_calendar(calendar_id: UUID, _: Manager, session: SessionDep) -> None:
    await service.delete_calendar(session, calendar_id)


@router.get("/projects/{key}/sla-policies")
async def list_sla_policies(key: str, user: Manager, session: SessionDep) -> list[SlaPolicyOut]:
    project = await get_project(session, user, key)
    return [
        SlaPolicyOut.model_validate(row) for row in await service.list_policies(session, project)
    ]


@router.put("/projects/{key}/sla-policies")
async def replace_sla_policies(
    key: str, body: SlaPoliciesIn, user: Manager, session: SessionDep
) -> list[SlaPolicyOut]:
    project = await get_project(session, user, key, lock=True)
    await service.replace_policies(session, project, body.policies)
    return [
        SlaPolicyOut.model_validate(row) for row in await service.list_policies(session, project)
    ]
