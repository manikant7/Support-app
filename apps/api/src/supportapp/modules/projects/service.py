from fastapi import HTTPException, status
from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.core.db import conflict_if_duplicate
from supportapp.modules.identity.models import User
from supportapp.modules.projects.access import in_visible_project, sees_all_projects, works_in
from supportapp.modules.projects.models import Project, project_access
from supportapp.modules.projects.schemas import ProjectAccess, ProjectCreate, ProjectUpdate
from supportapp.modules.projects.workflow import add_defaults


async def list_projects(session: AsyncSession, user: User) -> list[Project]:
    statement = (
        select(Project)
        .where(in_visible_project(user, Project.id))
        .order_by(Project.name, Project.key)
    )
    if not user.role.is_staff:
        statement = statement.where(~Project.is_archived)
    return list(await session.scalars(statement))


async def get_project(
    session: AsyncSession, user: User, key: str, *, lock: bool = False
) -> Project:
    """Not being allowed to see a project looks the same as the project not existing."""
    statement = select(Project).where(
        Project.key == key.upper(), in_visible_project(user, Project.id)
    )
    if lock:
        statement = statement.with_for_update()
    project = await session.scalar(statement)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such project")
    return project


async def create_project(session: AsyncSession, actor: User, data: ProjectCreate) -> Project:
    project = Project(**data.model_dump(), is_archived=False, restrict_transitions=False)
    async with conflict_if_duplicate(session, "another project has this key"):
        session.add(project)
    await add_defaults(session, project)
    if not sees_all_projects(actor):
        # Otherwise its creator could not open it.
        await session.execute(
            insert(project_access).values(user_id=actor.id, project_id=project.id)
        )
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


async def list_staff(session: AsyncSession, project: Project) -> list[User]:
    statement = select(User).where(works_in(project.id), User.is_active).order_by(User.name)
    return list(await session.scalars(statement))


async def get_access(session: AsyncSession, user: User) -> ProjectAccess:
    keys = await session.scalars(
        select(Project.key)
        .join(project_access, project_access.c.project_id == Project.id)
        .where(project_access.c.user_id == user.id)
        .order_by(Project.key)
    )
    return ProjectAccess(all_projects=user.all_projects, projects=list(keys))


async def set_access(session: AsyncSession, user: User, data: ProjectAccess) -> None:
    if not user.role.is_staff:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "only staff have a choice of projects"
        )
    wanted = set() if data.all_projects else set(data.projects)
    projects = list(await session.scalars(select(Project).where(Project.key.in_(wanted))))
    if len(projects) != len(wanted):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "no such project")
    # Two administrators saving at once would otherwise insert the same rows.
    await session.refresh(user, ["all_projects"], with_for_update={"of": User})
    user.all_projects = data.all_projects
    await session.execute(delete(project_access).where(project_access.c.user_id == user.id))
    if projects:
        rows = [{"user_id": user.id, "project_id": project.id} for project in projects]
        await session.execute(insert(project_access), rows)
