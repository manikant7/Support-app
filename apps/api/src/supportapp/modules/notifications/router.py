from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from supportapp.core.db import SessionDep
from supportapp.modules.identity.access import CurrentUser, Staff
from supportapp.modules.notifications import service
from supportapp.modules.notifications.schemas import (
    Channels,
    Following,
    NotificationPage,
    ReadUpTo,
    UnreadCount,
)
from supportapp.modules.tickets.access import get_ticket

router = APIRouter(tags=["notifications"])


@router.get("/notifications")
async def list_notifications(
    user: CurrentUser,
    session: SessionDep,
    cursor: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> NotificationPage:
    """The latest first."""
    items = await service.list_notifications(session, user, cursor, limit + 1)
    return NotificationPage(
        items=items[:limit], next_cursor=items[limit - 1].id if len(items) > limit else None
    )


@router.get("/notifications/unread")
async def count_unread_notifications(user: CurrentUser, session: SessionDep) -> UnreadCount:
    return UnreadCount(unread=await service.count_unread(session, user))


@router.post("/notifications/read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_all_notifications_read(
    body: ReadUpTo, user: CurrentUser, session: SessionDep
) -> None:
    await service.mark_read(session, user, up_to=body.up_to)


@router.post("/notifications/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_notification_read(
    notification_id: UUID, user: CurrentUser, session: SessionDep
) -> None:
    """Does nothing if you have no such notification."""
    await service.mark_read(session, user, only=notification_id)


@router.get("/notification-settings")
async def get_notification_settings(user: CurrentUser, session: SessionDep) -> list[Channels]:
    """How you hear of each kind of event. Customers only have one kind."""
    return await service.get_settings(session, user)


@router.put("/notification-settings")
async def set_notification_settings(
    body: list[Channels], user: CurrentUser, session: SessionDep
) -> list[Channels]:
    """Kinds that are left out go back to their defaults."""
    return await service.set_settings(session, user, body)


@router.get("/tickets/{key}/following")
async def get_following(key: str, user: Staff, session: SessionDep) -> Following:
    ticket = await get_ticket(session, user, key)
    return Following(following=await service.is_following(session, user, ticket))


@router.put("/tickets/{key}/following")
async def set_following(key: str, body: Following, user: Staff, session: SessionDep) -> Following:
    """Whether you want to hear of every comment. Commenting, being mentioned and being assigned
    turn it on."""
    ticket = await get_ticket(session, user, key)
    if body.following:
        await service.follow(session, ticket, {user.id})
    else:
        await service.unfollow(session, user, ticket)
    return body
