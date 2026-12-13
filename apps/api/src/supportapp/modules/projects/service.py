from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.core.db import conflict_if_duplicate
from supportapp.modules.identity.models import User
from supportapp.modules.projects.models import Project
from supportapp.modules.projects.schemas import ProjectCreate, ProjectUpdate


async def list_projects(session: AsyncSession, user: User) -> list[Project]:
    statement = select(Project).order_by(Project.name, Project.key)
    if not user.role.is_staff:
        statement = statement.where(Project.customer_visible, ~Project.is_archived)
    return list(await session.scalars(statement))


async def get_project(session: AsyncSession, user: User, key: str) -> Project:
    project = await session.scalar(select(Project).where(Project.key == key.upper()))
    if project is None or not (user.role.is_staff or project.customer_visible):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such project")
    return project


async def create_project(session: AsyncSession, data: ProjectCreate) -> Project:
    project = Project(**data.model_dump(), is_archived=False)
    async with conflict_if_duplicate(session, "another project has this key"):
        session.add(project)
    return project


def update_project(project: Project, data: ProjectUpdate) -> None:
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(project, field, value)


async def take_ticket_number(session: AsyncSession, project: Project) -> int:
    """Numbers have no gaps or duplicates, because the row stays locked until commit."""
    number = await session.scalar(
        update(Project)
        .where(Project.id == project.id)
        .values(last_ticket_number=Project.last_ticket_number + 1)
        .returning(Project.last_ticket_number)
        .execution_options(synchronize_session=False)
    )
    assert number is not None  # noqa: S101 - the project was just read
    return number
