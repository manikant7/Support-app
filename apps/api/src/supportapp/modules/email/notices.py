"""Email to customers about their tickets. What staff are told is not decided here."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.core.config import get_settings
from supportapp.modules.email.models import OutgoingEmail, OutgoingKind, OutgoingState
from supportapp.modules.email.outbox import queue
from supportapp.modules.email.text import escape_markdown
from supportapp.modules.identity.models import User
from supportapp.modules.tickets.activity import BY_EMAIL, Activity, ActivityKind, subscribe
from supportapp.modules.tickets.models import Attachment, Comment, Ticket, Visibility

# If the other side answers every email with a new one, this ends it.
MAX_CONFIRMATIONS_PER_HOUR = 10
# So that several files are one email.
FILES_DELAY = timedelta(minutes=1)


def ticket_url(ticket: Ticket, user: User) -> str:
    area = "agent/tickets" if user.role.is_staff else "portal/requests"
    return f"{get_settings().public_url}/{area}/{ticket.key}"


def _link(ticket: Ticket) -> str:
    return f"[Open your request {ticket.key}]({ticket_url(ticket, ticket.requester)})"


async def _confirm(session: AsyncSession, activity: Activity) -> None:
    ticket = activity.ticket
    recent = await session.scalar(
        select(func.count())
        .select_from(OutgoingEmail)
        .where(
            OutgoingEmail.recipient_id == ticket.requester_id,
            OutgoingEmail.kind == OutgoingKind.CONFIRMATION,
            OutgoingEmail.created_at > datetime.now(UTC) - timedelta(hours=1),
        )
    )
    if (recent or 0) >= MAX_CONFIRMATIONS_PER_HOUR:
        return
    # Without the text of the request: if the sender was forged, this goes to someone else, who
    # should not get whatever the real sender wrote.
    body = f"We have received your request **{ticket.key}** and will get back to you.\n\n" + _link(
        ticket
    )
    await queue(
        session, OutgoingKind.CONFIRMATION, ticket.requester, ticket.title, body, ticket=ticket
    )


async def _pass_on(session: AsyncSession, ticket: Ticket, entry: Comment, actor: User) -> None:
    author = escape_markdown(entry.author_name or actor.name)
    body = f"**{author}** wrote:\n\n{entry.body}\n\n{_link(ticket)}"
    await queue(session, OutgoingKind.MESSAGE, ticket.requester, ticket.title, body, ticket=ticket)


async def _mention_files(
    session: AsyncSession, ticket: Ticket, entry: Attachment, actor: User
) -> None:
    waiting = await session.scalar(
        select(OutgoingEmail.id)
        .where(
            OutgoingEmail.ticket_id == ticket.id,
            OutgoingEmail.recipient_id == ticket.requester_id,
            OutgoingEmail.kind == OutgoingKind.FILES,
            OutgoingEmail.state == OutgoingState.QUEUED,
        )
        .limit(1)
    )
    if waiting:
        return
    author = escape_markdown(entry.author_name or actor.name)
    body = f"**{author}** has added files to your request.\n\n{_link(ticket)}"
    await queue(
        session,
        OutgoingKind.FILES,
        ticket.requester,
        ticket.title,
        body,
        ticket=ticket,
        delay=FILES_DELAY,
    )


@subscribe
async def email_requester(session: AsyncSession, activity: Activity) -> None:
    if activity.is_import:
        return
    ticket, entry, requester = activity.ticket, activity.entry, activity.ticket.requester
    is_staff = requester.role.is_staff
    # Customers are told nothing about tickets that they cannot open.
    if not is_staff and not ticket.project.customer_visible:
        return
    if activity.kind is ActivityKind.CREATED:
        # Tickets from another system are not new, and may be many.
        if activity.origin == BY_EMAIL or not (is_staff or activity.origin.startswith("sync:")):
            await _confirm(session, activity)
    elif (
        isinstance(entry, Comment | Attachment)
        and entry.visibility is Visibility.PUBLIC
        and not is_staff
        and activity.author.role.is_staff  # So the requester never gets their own words.
    ):
        if isinstance(entry, Attachment):
            await _mention_files(session, ticket, entry, activity.author)
        elif activity.answers:
            await _pass_on(session, ticket, entry, activity.author)
