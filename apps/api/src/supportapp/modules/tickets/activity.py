"""Tells other modules what happens to tickets.

Modules above this one subscribe, because this one cannot import them. A subscriber runs inside the
transaction that makes the change. It must be quick, and leave the work to a job, which then exists
exactly if the change does:

    @subscribe
    async def notify(session: AsyncSession, activity: Activity) -> None:
        await enqueue(session, send_notifications, ticket_id=str(activity.ticket.id))

Import the file with the subscriber in `supportapp/subscribers.py`.
"""

from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.modules.identity.models import User
from supportapp.modules.tickets.models import Attachment, Comment, HistoryEntry, Ticket

_ORIGIN = "ticket_activity_origin"
_IMPORTING = "ticket_activity_importing"
BY_PERSON = "person"
BY_AUTOMATION = "automation"
BY_EMAIL = "email"


class ActivityKind(StrEnum):
    CREATED = "created"
    CHANGED = "changed"
    COMMENTED = "commented"
    ATTACHED = "attached"


@dataclass(frozen=True, slots=True)
class Activity:
    kind: ActivityKind
    ticket: Ticket
    """With `project`, `type`, `status`, `requester`, `assignee`, `team` and `timers` loaded."""
    actor: User
    origin: str
    """What caused it: one of the constants above, or "sync:" and the ID of a connection. Lets a
    subscriber ignore what it did itself."""
    entry: HistoryEntry | Comment | Attachment
    """History for created and changed, otherwise the comment or file. It has an ID."""
    is_import: bool = False
    """It happened elsewhere before that system was connected, and is only copied now. Nobody is
    waiting for it, so nobody must be told, and no rule may react to it."""
    answers: bool = True
    """False for a comment that staff or a connection only bring, for a customer who may be unknown
    here."""

    @property
    def author(self) -> User:
        """Who wrote it. The actor may only have brought it from elsewhere."""
        return self.actor if isinstance(self.entry, HistoryEntry) else self.entry.author


type Subscriber = Callable[[AsyncSession, Activity], Awaitable[None]]

_subscribers: list[Subscriber] = []


def subscribe(subscriber: Subscriber) -> Subscriber:
    _subscribers.append(subscriber)
    return subscriber


@contextmanager
def caused_by(session: AsyncSession, origin: str) -> Generator[None]:
    """Everything that happens to tickets in this session inside the block has this origin."""
    before = session.info.get(_ORIGIN, BY_PERSON)
    session.info[_ORIGIN] = origin
    try:
        yield
    finally:
        session.info[_ORIGIN] = before


@contextmanager
def importing(session: AsyncSession) -> Generator[None]:
    """Everything that happens to tickets in this session inside the block has `is_import`."""
    before = session.info.get(_IMPORTING, False)
    session.info[_IMPORTING] = True
    try:
        yield
    finally:
        session.info[_IMPORTING] = before


def current_origin(session: AsyncSession) -> str:
    origin: str = session.info.get(_ORIGIN, BY_PERSON)
    return origin


async def announce(
    session: AsyncSession,
    kind: ActivityKind,
    ticket: Ticket,
    actor: User,
    entry: HistoryEntry | Comment | Attachment,
    *,
    answers: bool = True,
) -> None:
    session.add(entry)
    await session.flush()
    is_import: bool = session.info.get(_IMPORTING, False)
    activity = Activity(kind, ticket, actor, current_origin(session), entry, is_import, answers)
    for subscriber in _subscribers:
        await subscriber(session, activity)
