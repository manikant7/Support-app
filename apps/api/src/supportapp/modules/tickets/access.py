"""The single place that decides which tickets and entries a user can see.

Every query for tickets, comments or attachments on behalf of a user must use these.
"""

import re

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, and_, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, joinedload
from sqlalchemy.orm.interfaces import ORMOption

from supportapp.modules.identity.models import User
from supportapp.modules.projects.models import Project
from supportapp.modules.tickets.models import Attachment, Comment, Ticket, Visibility

TICKET_KEY = re.compile(r"([A-Za-z][A-Za-z0-9]{1,9})-([1-9][0-9]{0,8})")


def visible_tickets(user: User) -> ColumnElement[bool]:
    """Staff see every ticket. Customers see their own and their organisation's, in projects
    that are open to customers."""
    if user.role.is_staff:
        return true()
    own = Ticket.requester_id == user.id
    if user.customer_org_id is not None:
        own = or_(own, Ticket.customer_org_id == user.customer_org_id)
    return and_(Ticket.project.has(Project.customer_visible), own)


def visible_entries(user: User, model: type[Comment] | type[Attachment]) -> ColumnElement[bool]:
    """Customers never see internal notes or files."""
    return true() if user.role.is_staff else model.visibility == Visibility.PUBLIC


def load_person(
    relation: InstrumentedAttribute[User] | InstrumentedAttribute[User | None],
) -> ORMOption:
    """Load a user for display, without their organisation."""
    return joinedload(relation).lazyload(User.customer_org)


def ticket_relations() -> list[ORMOption]:
    return [
        joinedload(Ticket.project),
        joinedload(Ticket.team),
        joinedload(Ticket.customer_org),
        load_person(Ticket.requester),
        load_person(Ticket.assignee),
    ]


async def get_ticket(session: AsyncSession, user: User, key: str, *, lock: bool = False) -> Ticket:
    """Not being allowed to see a ticket looks the same as the ticket not existing."""
    ticket = None
    if match := TICKET_KEY.fullmatch(key):
        statement = (
            select(Ticket)
            .join(Ticket.project)
            .where(
                Project.key == match[1].upper(),
                Ticket.number == int(match[2]),
                visible_tickets(user),
            )
            .options(*ticket_relations())
        )
        if lock:
            statement = statement.with_for_update(of=Ticket)
        ticket = await session.scalar(statement)
    if ticket is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such ticket")
    return ticket
