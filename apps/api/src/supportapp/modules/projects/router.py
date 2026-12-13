from uuid import UUID

from fastapi import APIRouter, status

from supportapp.core.db import SessionDep
from supportapp.modules.identity.access import Admin, CurrentUser, Manager, Staff
from supportapp.modules.identity.schemas import Ref
from supportapp.modules.identity.service import get_user
from supportapp.modules.projects import service, workflow
from supportapp.modules.projects.schemas import (
    CustomFieldOut,
    CustomFieldsIn,
    ProjectAccess,
    ProjectConfig,
    ProjectCreate,
    ProjectOut,
    ProjectUpdate,
    TicketTypesIn,
    WorkflowIn,
    WorkflowOut,
)

router = APIRouter(tags=["projects"])


@router.get("/projects")
async def list_projects(user: CurrentUser, session: SessionDep) -> list[ProjectOut]:
    projects = await service.list_projects(session, user)
    return [ProjectOut.model_validate(project) for project in projects]


@router.post("/projects", status_code=status.HTTP_201_CREATED)
async def create_project(body: ProjectCreate, user: Manager, session: SessionDep) -> ProjectOut:
    return ProjectOut.model_validate(await service.create_project(session, user, body))


@router.patch("/projects/{key}")
async def update_project(
    key: str, body: ProjectUpdate, user: Manager, session: SessionDep
) -> ProjectOut:
    project = await service.get_project(session, user, key)
    service.update_project(project, body)
    return ProjectOut.model_validate(project)


@router.get("/projects/{key}/config")
async def get_project_config(key: str, user: Staff, session: SessionDep) -> ProjectConfig:
    project = await service.get_project(session, user, key)
    return ProjectConfig(
        workflow=await workflow.get_workflow(session, project),
        types=[Ref.model_validate(row) for row in await workflow.list_types(session, project.id)],
        fields=[
            CustomFieldOut.model_validate(row)
            for row in await workflow.list_fields(session, project.id)
        ],
        staff=[Ref.model_validate(person) for person in await service.list_staff(session, project)],
    )


@router.get("/projects/{key}/customer-fields")
async def list_customer_fields(
    key: str, user: CurrentUser, session: SessionDep
) -> list[CustomFieldOut]:
    """The custom fields that customers can see and fill in."""
    project = await service.get_project(session, user, key)
    fields = await workflow.list_fields(session, project.id, customer=True)
    return [CustomFieldOut.model_validate(field) for field in fields]


@router.put("/projects/{key}/workflow")
async def replace_workflow(
    key: str, body: WorkflowIn, user: Manager, session: SessionDep
) -> WorkflowOut:
    project = await service.get_project(session, user, key, lock=True)
    await workflow.replace_workflow(session, project, body)
    return await workflow.get_workflow(session, project)


@router.put("/projects/{key}/types")
async def replace_ticket_types(
    key: str, body: TicketTypesIn, user: Manager, session: SessionDep
) -> list[Ref]:
    project = await service.get_project(session, user, key, lock=True)
    rows = await workflow.replace_types(session, project, body.types)
    return [Ref.model_validate(row) for row in rows]


@router.put("/projects/{key}/fields")
async def replace_custom_fields(
    key: str, body: CustomFieldsIn, user: Manager, session: SessionDep
) -> list[CustomFieldOut]:
    project = await service.get_project(session, user, key, lock=True)
    rows = await workflow.replace_fields(session, project, body.fields)
    return [CustomFieldOut.model_validate(row) for row in rows]


@router.get("/users/{user_id}/project-access")
async def get_project_access(user_id: UUID, _: Admin, session: SessionDep) -> ProjectAccess:
    return await service.get_access(session, await get_user(session, user_id))


@router.put("/users/{user_id}/project-access")
async def set_project_access(
    user_id: UUID, body: ProjectAccess, _: Admin, session: SessionDep
) -> ProjectAccess:
    """Has no effect on administrators, who always see every project."""
    user = await get_user(session, user_id)
    await service.set_access(session, user, body)
    return await service.get_access(session, user)
