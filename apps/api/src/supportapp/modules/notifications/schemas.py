from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from supportapp.modules.notifications.models import NotificationKind


class NotificationOut(BaseModel):
    id: UUID
    kind: NotificationKind
    actor: str | None
    """The name of who caused it. Nobody for service levels."""
    ticket_key: str
    ticket_title: str
    comment_id: UUID | None
    created_at: datetime
    is_read: bool


class NotificationPage(BaseModel):
    items: list[NotificationOut]
    next_cursor: UUID | None
    """Pass as `cursor` to get the next page. Null on the last page."""


class UnreadCount(BaseModel):
    unread: int
    """Never more than 100, which means 100 or more."""


class ReadUpTo(BaseModel):
    up_to: UUID
    """The latest notification that you have seen. Later ones stay unread."""


class Following(BaseModel):
    following: bool


class Channels(BaseModel):
    kind: NotificationKind
    in_app: bool
    email: bool
