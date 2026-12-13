"""Notices changes of tickets here."""

from uuid import uuid7

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from supportapp.modules.integrations import clock
from supportapp.modules.integrations.models import ExternalLink, LinkState, ProjectLink, Review
from supportapp.modules.integrations.queue import wake_ticket
from supportapp.modules.integrations.run import locked_links
from supportapp.modules.tickets.activity import Activity, ActivityKind, subscribe


@subscribe
async def follow(session: AsyncSession, activity: Activity) -> None:
    """Marks every link of the ticket as due, except the one that the change came through. This
    locks the link until the change is committed, so a run that has read the old state notices."""
    ticket = activity.ticket
    if activity.kind is ActivityKind.CREATED:
        if not activity.is_import:
            await _link_new_ticket(session, activity)
        return
    if not await session.scalar(select(exists().where(ExternalLink.ticket_id == ticket.id))):
        return
    links = await session.scalars(
        locked_links(ticket.id)
        .options(joinedload(ExternalLink.project_link))
        .with_for_update(of=ExternalLink)
        .execution_options(populate_existing=True)
    )
    for link in links:
        project_link = link.project_link
        if (
            f"sync:{link.connection_id}" == activity.origin
            or project_link is None
            or not project_link.direction.outgoing
            or link.review in (Review.DETACHED, Review.DUPLICATE)
        ):
            continue
        link.due_at = clock.now()
        link.requests += 1
        await session.flush()
        await wake_ticket(session, link.id, link.connection_id)


async def _link_new_ticket(session: AsyncSession, activity: Activity) -> None:
    """Also while the link is paused, so that nothing is missing afterwards."""
    project_links = await session.scalars(
        select(ProjectLink)
        .where(
            ProjectLink.project_id == activity.ticket.project_id,
            ProjectLink.state != LinkState.DRAFT,
            ProjectLink.direction.in_(["out", "both"]),
        )
        .order_by(ProjectLink.connection_id)
    )
    now = clock.now()
    for project_link in list(project_links):
        if f"sync:{project_link.connection_id}" == activity.origin:
            continue
        link = ExternalLink(
            id=uuid7(),
            connection_id=project_link.connection_id,
            project_link_id=project_link.id,
            ticket_id=activity.ticket.id,
            bases={},
            sending={},
            problems={},
            requests=1,
            due_at=now,
            first_seen_at=now,
        )
        session.add(link)
        await session.flush()
        await wake_ticket(session, link.id, link.connection_id)
