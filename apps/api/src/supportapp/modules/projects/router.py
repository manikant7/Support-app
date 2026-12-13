from fastapi import APIRouter, status

from supportapp.core.db import SessionDep
from supportapp.modules.identity.access import CurrentUser, Manager
from supportapp.modules.projects import service
from supportapp.modules.projects.schemas import ProjectCreate, ProjectOut, ProjectUpdate

router = APIRouter(prefix="/projects", tags=["projects"])


@router.get("")
async def list_projects(user: CurrentUser, session: SessionDep) -> list[ProjectOut]:
    projects = await service.list_projects(session, user)
    return [ProjectOut.model_validate(project) for project in projects]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_project(body: ProjectCreate, _: Manager, session: SessionDep) -> ProjectOut:
    return ProjectOut.model_validate(await service.create_project(session, body))


@router.patch("/{key}")
async def update_project(
    key: str, body: ProjectUpdate, user: Manager, session: SessionDep
) -> ProjectOut:
    project = await service.get_project(session, user, key)
    service.update_project(project, body)
    return ProjectOut.model_validate(project)
