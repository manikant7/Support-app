"""The single place that decides which projects a user can see. Access to tickets, articles and
everything else in a project builds on it."""

from uuid import UUID

from sqlalchemy import ColumnElement, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from supportapp.modules.identity.models import STAFF_ROLES, Role, User
from supportapp.modules.projects.models import Project, project_access


def sees_all_projects(user: User) -> bool:
    return user.role is Role.ADMIN or (user.role.is_staff and user.all_projects)


def in_visible_project(
    user: User, column: InstrumentedAttribute[UUID] | InstrumentedAttribute[UUID | None]
) -> ColumnElement[bool]:
    """Whether a column holds the ID of a project that the user can see."""
    if sees_all_projects(user):
        return true()
    if user.role.is_staff:
        return column.in_(
            select(project_access.c.project_id).where(project_access.c.user_id == user.id)
        )
    return column.in_(select(Project.id).where(Project.customer_visible))


def works_in(project_id: UUID | InstrumentedAttribute[UUID]) -> ColumnElement[bool]:
    """Which users are staff of a project."""
    return User.role.in_(STAFF_ROLES) & or_(
        User.role == Role.ADMIN,
        User.all_projects,
        User.id.in_(
            select(project_access.c.user_id).where(project_access.c.project_id == project_id)
        ),
    )


async def visible_project_keys(session: AsyncSession, user: User) -> set[str] | None:
    """None means all projects, including future ones."""
    if sees_all_projects(user):
        return None
    return set(
        await session.scalars(select(Project.key).where(in_visible_project(user, Project.id)))
    )
