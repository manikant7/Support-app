from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from supportapp.modules.identity.models import Role, User
from supportapp.modules.projects.access import in_visible_project, sees_all_projects
from supportapp.modules.projects.service import get_project
from supportapp.modules.replies.models import CannedReply
from supportapp.modules.replies.schemas import WRITER, CannedReplyIn
from supportapp.modules.tickets.models import Ticket
from supportapp.modules.tickets.templates import render, ticket_values

MAX_LISTED = 1000


def _visible_replies(user: User) -> ColumnElement[bool]:
    """Every query for canned replies on behalf of a user must use this."""
    return or_(
        CannedReply.owner_id == user.id,
        and_(
            CannedReply.owner_id.is_(None),
            or_(CannedReply.project_id.is_(None), in_visible_project(user, CannedReply.project_id)),
        ),
    )


def can_edit(user: User, owner_id: UUID | None, project_id: UUID | None) -> bool:
    """For replies that the user can see. Those for all projects also concern projects that a
    limited manager cannot see."""
    if owner_id is not None:
        return owner_id == user.id
    if user.role not in (Role.MANAGER, Role.ADMIN):
        return False
    return project_id is not None or sees_all_projects(user)


async def list_replies(
    session: AsyncSession, user: User, ticket: Ticket | None = None
) -> list[CannedReply]:
    """With a ticket, only those that can be used for it."""
    statement = (
        select(CannedReply)
        .where(_visible_replies(user))
        .order_by(CannedReply.title, CannedReply.id)
        .limit(MAX_LISTED)
        .options(joinedload(CannedReply.project))
    )
    if ticket:
        statement = statement.where(
            or_(CannedReply.project_id.is_(None), CannedReply.project_id == ticket.project_id)
        )
    return list(await session.scalars(statement))


async def get_editable(session: AsyncSession, user: User, reply_id: UUID) -> CannedReply:
    reply = await session.scalar(
        select(CannedReply).where(CannedReply.id == reply_id, _visible_replies(user))
    )
    if reply is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such reply")
    _require_editable(user, reply.owner_id, reply.project_id)
    return reply


def _require_editable(user: User, owner_id: UUID | None, project_id: UUID | None) -> None:
    if not can_edit(user, owner_id, project_id):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "only managers of these projects can change shared replies"
        )


async def save_reply(
    session: AsyncSession, user: User, reply: CannedReply, data: CannedReplyIn
) -> CannedReply:
    """`reply` is new, or comes from `get_editable`."""
    project = await get_project(session, user, data.project) if data.project else None
    owner_id = user.id if data.is_personal else None
    _require_editable(user, owner_id, project.id if project else None)
    reply.owner_id = owner_id
    reply.project = project
    reply.title = data.title
    reply.body = data.body
    session.add(reply)
    await session.flush()
    return reply


def render_reply(user: User, ticket: Ticket, reply: CannedReply) -> str:
    return render(reply.body, ticket_values(ticket) | {WRITER: user.name})
