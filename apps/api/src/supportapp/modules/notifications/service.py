from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import Select, and_, delete, func, literal, or_, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager

from supportapp.core.events import publish_to
from supportapp.modules.identity.models import CURRENT_STAFF, User
from supportapp.modules.notifications.models import (
    Follower,
    Notification,
    NotificationKind,
    NotificationSettings,
)
from supportapp.modules.notifications.schemas import Channels, NotificationOut
from supportapp.modules.projects.models import StatusCategory
from supportapp.modules.tickets.access import load_person, visible_entries, visible_tickets
from supportapp.modules.tickets.models import Comment, Ticket

MAX_COUNTED = 100
DELETE_AT_ONCE = 1000
KEEP_READ = timedelta(days=30)
KEEP_UNREAD = timedelta(days=90)
KEEP_FOLLOWERS = timedelta(days=90)
"""After the last change of a closed ticket."""

# Whether to use in_app and email.
DEFAULTS: dict[NotificationKind, tuple[bool, bool]] = {
    NotificationKind.MENTIONED: (True, True),
    NotificationKind.ASSIGNED: (True, True),
    NotificationKind.COMMENTED: (True, False),
    NotificationKind.TEAM_ASSIGNED: (False, False),
    NotificationKind.SLA_BREACHED: (True, True),
    NotificationKind.SLA_DUE_SOON: (True, True),
}


# Settings


def channels_for(
    user: User, stored: dict[str, dict[str, bool]] | None
) -> dict[NotificationKind, Channels]:
    """For every kind that the user can get, the most important first."""
    kinds = NotificationKind if user.role.is_staff else [NotificationKind.MENTIONED]
    return {
        kind: Channels.model_validate(
            {"kind": kind, "in_app": DEFAULTS[kind][0], "email": DEFAULTS[kind][1]}
            | (stored or {}).get(kind, {})
        )
        for kind in kinds
    }


async def get_settings(session: AsyncSession, user: User) -> list[Channels]:
    stored = await session.get(NotificationSettings, user.id)
    return list(channels_for(user, stored.channels if stored else None).values())


async def set_settings(session: AsyncSession, user: User, wanted: list[Channels]) -> list[Channels]:
    channels = {item.kind.value: {"in_app": item.in_app, "email": item.email} for item in wanted}
    await session.execute(
        insert(NotificationSettings)
        .values(user_id=user.id, channels=channels)
        .on_conflict_do_update(
            index_elements=[NotificationSettings.user_id], set_={"channels": channels}
        )
    )
    return list(channels_for(user, channels).values())


# Following


async def follow(session: AsyncSession, ticket: Ticket, user_ids: Iterable[UUID]) -> None:
    """Leaves out everyone who is not staff."""
    await session.execute(
        insert(Follower)
        .from_select(
            ["ticket_id", "user_id"],
            select(literal(ticket.id, Ticket.id.type), User.id).where(
                User.id.in_(list(user_ids)), text(CURRENT_STAFF)
            ),
        )
        .on_conflict_do_nothing()
    )


async def unfollow(session: AsyncSession, user: User, ticket: Ticket) -> None:
    await session.execute(
        delete(Follower).where(Follower.ticket_id == ticket.id, Follower.user_id == user.id)
    )


async def is_following(session: AsyncSession, user: User, ticket: Ticket) -> bool:
    return await session.get(Follower, (ticket.id, user.id)) is not None


# Reading


def _shown[T](user: User, statement: Select[T]) -> Select[T]:
    """Only what the user can still see, even if it was sent when they could see more."""
    statement = (
        statement.join(Notification.ticket)
        .outerjoin(Notification.comment)
        .where(Notification.user_id == user.id, Notification.in_app, visible_tickets(user))
        .where(or_(Notification.comment_id.is_(None), visible_entries(user, Comment)))
    )
    if user.role.is_staff:
        return statement
    return statement.where(Notification.kind == NotificationKind.MENTIONED)


async def list_notifications(
    session: AsyncSession, user: User, before: UUID | None, limit: int
) -> list[NotificationOut]:
    statement = (
        _shown(user, select(Notification))
        .order_by(Notification.id.desc())
        .limit(limit)
        .options(
            contains_eager(Notification.ticket).joinedload(Ticket.project),
            contains_eager(Notification.comment).load_only(Comment.author_name),
            load_person(Notification.actor),
        )
    )
    if before is not None:
        statement = statement.where(Notification.id < before)
    return [
        NotificationOut(
            id=item.id,
            kind=item.kind,
            actor=(item.comment and item.comment.author_name) or (item.actor and item.actor.name),
            ticket_key=item.ticket.key,
            ticket_title=item.ticket.title,
            comment_id=item.comment_id,
            created_at=item.created_at,
            is_read=item.read_at is not None,
        )
        for item in await session.scalars(statement)
    ]


async def count_unread(session: AsyncSession, user: User) -> int:
    unread = (
        _shown(user, select(Notification.id))
        .where(Notification.read_at.is_(None))
        .limit(MAX_COUNTED)
        .subquery()
    )
    return await session.scalar(select(func.count()).select_from(unread)) or 0


async def mark_read(
    session: AsyncSession, user: User, *, only: UUID | None = None, up_to: UUID | None = None
) -> None:
    statement = update(Notification).where(
        Notification.user_id == user.id, Notification.in_app, Notification.read_at.is_(None)
    )
    if only is not None:
        statement = statement.where(Notification.id == only)
    if up_to is not None:
        statement = statement.where(Notification.id <= up_to)
    await session.execute(
        statement.values(read_at=datetime.now(UTC)).execution_options(synchronize_session=False)
    )
    await publish_to(session, "notification", [user.id])  # For their other windows.


# Deleting


def _first_id_at(moment: datetime) -> UUID:
    """The lowest UUID of version 7 that can have been created then."""
    milliseconds = int(moment.timestamp() * 1000)
    return UUID(int=milliseconds << 80 | 0x7 << 76 | 0b10 << 62)


async def delete_old_notifications(session: AsyncSession, after: UUID) -> UUID | None:
    """Looks at those that follow `after`. Returns where to go on, or None at the end."""
    now = datetime.now(UTC)
    old = (
        select(Notification.id)
        .where(
            Notification.id > after,
            Notification.id < _first_id_at(now - KEEP_READ),
            or_(
                Notification.read_at < now - KEEP_READ,
                Notification.id < _first_id_at(now - KEEP_UNREAD),
            ),
        )
        .order_by(Notification.id)
        .limit(DELETE_AT_ONCE)
    )
    deleted = await session.scalars(
        delete(Notification)
        .where(Notification.id.in_(old))
        .returning(Notification.id)
        .execution_options(synchronize_session=False)
    )
    ids = list(deleted)
    return max(ids) if len(ids) == DELETE_AT_ONCE else None


async def delete_old_followers(session: AsyncSession) -> int:
    """Of tickets that were closed long ago. Returns how many."""
    key = tuple_(Follower.ticket_id, Follower.user_id)
    old = (
        select(Follower.ticket_id, Follower.user_id)
        .join(Ticket, Ticket.id == Follower.ticket_id)
        .where(
            and_(
                Ticket.status_category == StatusCategory.CLOSED,
                Ticket.updated_at < datetime.now(UTC) - KEEP_FOLLOWERS,
            )
        )
        .limit(DELETE_AT_ONCE)
    )
    deleted = await session.execute(
        delete(Follower)
        .where(key.in_(old))
        .returning(Follower.user_id)
        .execution_options(synchronize_session=False)
    )
    return len(deleted.all())
