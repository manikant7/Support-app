"""The single place that decides which tickets and entries a user can see.

Every query for tickets, comments or attachments on behalf of a user must use these.
"""

import re
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, and_, or_, select, text, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, joinedload, selectinload
from sqlalchemy.orm.interfaces import ORMOption

from supportapp.modules.identity.models import CURRENT_CUSTOMER, CURRENT_STAFF, User
from supportapp.modules.projects.access import in_visible_project, works_in
from supportapp.modules.projects.models import Project
from supportapp.modules.tickets.models import Attachment, Comment, Ticket, Visibility

TICKET_KEY = re.compile(r"([A-Za-z][A-Za-z0-9]{1,9})-([1-9][0-9]{0,8})")


def visible_tickets(user: User) -> ColumnElement[bool]:
    """Staff see every ticket in their projects. Customers see their own and their
    organisation's, in projects that are open to customers."""
    in_project = in_visible_project(user, Ticket.project_id)
    if user.role.is_staff:
        return in_project
    own = Ticket.requester_id == user.id
    if user.customer_org_id is not None:
        own = or_(own, Ticket.customer_org_id == user.customer_org_id)
    return and_(in_project, own)


def visible_entries(user: User, model: type[Comment] | type[Attachment]) -> ColumnElement[bool]:
    """Customers never see internal notes or files."""
    return true() if user.role.is_staff else model.visibility == Visibility.PUBLIC


def readers(ticket: Ticket, visibility: Visibility) -> list[ColumnElement[bool]]:
    """The reverse of the two above: who can see what is written on a ticket. A user belongs to them
    if any of these conditions holds. They are separate, because each has an index of its own."""
    groups = [and_(text(CURRENT_STAFF), works_in(ticket.project_id))]
    if visibility is Visibility.PUBLIC and ticket.project.customer_visible:
        customer = text(CURRENT_CUSTOMER)
        groups.append(and_(customer, User.id == ticket.requester_id))
        if ticket.customer_org_id is not None:
            groups.append(and_(customer, User.customer_org_id == ticket.customer_org_id))
    return groups


def load_person(
    relation: InstrumentedAttribute[User] | InstrumentedAttribute[User | None],
) -> ORMOption:
    """Load a user for display, without their organisation."""
    return joinedload(relation).lazyload(User.customer_org)


def ticket_relations() -> list[ORMOption]:
    return [
        joinedload(Ticket.project),
        joinedload(Ticket.type),
        joinedload(Ticket.status),
        selectinload(Ticket.timers),
        joinedload(Ticket.team),
        joinedload(Ticket.customer_org),
        load_person(Ticket.requester),
        load_person(Ticket.assignee),
    ]


async def load_ticket(
    session: AsyncSession, ticket_id: UUID, *, lock: bool = False
) -> Ticket | None:
    """For jobs, which act for nobody. Anything shown to a user must use `get_ticket`."""
    statement = select(Ticket).where(Ticket.id == ticket_id).options(*ticket_relations())
    if lock:
        statement = statement.with_for_update(of=Ticket).execution_options(populate_existing=True)
    return await session.scalar(statement)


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
            # Without populate_existing, a ticket that was read before would keep its old values.
            statement = statement.with_for_update(of=Ticket).execution_options(
                populate_existing=True
            )
        ticket = await session.scalar(statement)
    if ticket is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such ticket")
    return ticket
