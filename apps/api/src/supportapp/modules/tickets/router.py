import asyncio
import json
from collections.abc import AsyncGenerator
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Form, Query, UploadFile, status
from fastapi.responses import StreamingResponse

from supportapp.core.db import SessionDep
from supportapp.core.events import bus
from supportapp.core.types import SearchText
from supportapp.modules.identity.access import CurrentUser, Staff
from supportapp.modules.projects.access import visible_project_keys
from supportapp.modules.tickets import attachments, mentions, service
from supportapp.modules.tickets.access import get_ticket as get_visible_ticket
from supportapp.modules.tickets.models import Visibility
from supportapp.modules.tickets.schemas import (
    AttachmentOut,
    CommentCreate,
    CommentOut,
    HistoryEntryOut,
    MentionableOut,
    TicketCreate,
    TicketFilters,
    TicketOut,
    TicketPage,
    TicketSort,
    TicketUpdate,
)

router = APIRouter(tags=["tickets"])

KEEP_ALIVE_SECONDS = 20
# Streams end regularly, so that a signed-out or deactivated user does not stay connected.
MAX_STREAM_SECONDS = 600


class TicketQuery(TicketFilters):
    sort: TicketSort = TicketSort.UPDATED
    cursor: str | None = None
    limit: Annotated[int, Query(ge=1, le=100)] = 50


@router.get("/tickets")
async def list_tickets(
    query: Annotated[TicketQuery, Query()], user: CurrentUser, session: SessionDep
) -> TicketPage:
    tickets, next_cursor = await service.list_tickets(
        session, user, query, query.sort, query.cursor, query.limit
    )
    return TicketPage(
        items=[service.show_summary(user, ticket) for ticket in tickets], next_cursor=next_cursor
    )


@router.post("/tickets", status_code=status.HTTP_201_CREATED)
async def create_ticket(body: TicketCreate, user: CurrentUser, session: SessionDep) -> TicketOut:
    ticket = await service.create_ticket(session, user, body)
    return await service.show_ticket(session, user, ticket)


@router.get("/tickets/{key}")
async def get_ticket(key: str, user: CurrentUser, session: SessionDep) -> TicketOut:
    ticket = await get_visible_ticket(session, user, key)
    return await service.show_ticket(session, user, ticket)


@router.patch("/tickets/{key}")
async def update_ticket(
    key: str, body: TicketUpdate, user: Staff, session: SessionDep
) -> TicketOut:
    ticket = await get_visible_ticket(session, user, key, lock=True)
    await service.update_ticket(session, user, ticket, body)
    return await service.show_ticket(session, user, ticket)


@router.get("/tickets/{key}/comments")
async def list_comments(key: str, user: CurrentUser, session: SessionDep) -> list[CommentOut]:
    ticket = await get_visible_ticket(session, user, key)
    comments = await service.list_comments(session, user, ticket)
    return [CommentOut.model_validate(comment) for comment in comments]


@router.post("/tickets/{key}/comments", status_code=status.HTTP_201_CREATED)
async def add_comment(
    key: str, body: CommentCreate, user: CurrentUser, session: SessionDep
) -> CommentOut:
    ticket = await get_visible_ticket(session, user, key, lock=True)
    return CommentOut.model_validate(await service.add_comment(session, user, ticket, body))


@router.get("/tickets/{key}/mentionable")
async def list_mentionable(
    key: str, visibility: Visibility, user: CurrentUser, session: SessionDep, q: SearchText = ""
) -> MentionableOut:
    """Up to 8 people who can be mentioned in a comment with this visibility. Every word of `q` must
    begin a word of the name, or for staff also of the email address before the @. Without `q`,
    these are people who already take part in the ticket."""
    ticket = await get_visible_ticket(session, user, key)
    return await mentions.suggest(session, user, ticket, visibility, q)


@router.get("/tickets/{key}/attachments")
async def list_attachments(key: str, user: CurrentUser, session: SessionDep) -> list[AttachmentOut]:
    ticket = await get_visible_ticket(session, user, key)
    files = await service.list_attachments(session, user, ticket)
    return [AttachmentOut.model_validate(file) for file in files]


@router.post("/tickets/{key}/attachments", status_code=status.HTTP_201_CREATED)
async def add_attachment(
    key: str,
    file: UploadFile,
    visibility: Annotated[Visibility, Form()],
    user: CurrentUser,
    session: SessionDep,
) -> AttachmentOut:
    ticket = await get_visible_ticket(session, user, key)
    return AttachmentOut.model_validate(
        await attachments.add_attachment(session, user, ticket, file, visibility)
    )


@router.get("/attachments/{attachment_id}/content", response_class=StreamingResponse)
async def download_attachment(
    attachment_id: UUID, user: CurrentUser, session: SessionDep
) -> StreamingResponse:
    return await attachments.download(
        await attachments.get_attachment(session, user, attachment_id)
    )


@router.get("/tickets/{key}/history")
async def get_history(key: str, user: Staff, session: SessionDep) -> list[HistoryEntryOut]:
    ticket = await get_visible_ticket(session, user, key)
    entries = await service.list_history(session, ticket)
    return [HistoryEntryOut.model_validate(entry) for entry in entries]


def _concerns(event: str, project_keys: set[str] | None) -> bool:
    """Whether an event is about a ticket in one of these projects. None means all."""
    if project_keys is None:
        return True
    key = json.loads(event).get("key", "")
    return key.rpartition("-")[0] in project_keys


def event_for(event: str, user_id: UUID, project_keys: set[str] | None) -> str | None:
    """What a user may know of an event. None if it does not concern them."""
    data: dict[str, Any] = json.loads(event)
    if "to" in data:
        return json.dumps({"kind": data["kind"]}) if str(user_id) in data["to"] else None
    return event if _concerns(event, project_keys) else None


async def event_stream(user_id: UUID, project_keys: set[str] | None) -> AsyncGenerator[str]:
    loop = asyncio.get_running_loop()
    ends_at = loop.time() + MAX_STREAM_SECONDS
    with bus.subscribe() as queue:
        # Sent after subscribing, so a client that refetches now cannot miss anything.
        yield "retry: 2000\n: connected\n\n"
        while loop.time() < ends_at:
            try:
                event = await asyncio.wait_for(queue.get(), KEEP_ALIVE_SECONDS)
            except TimeoutError:
                yield ": keep-alive\n\n"
                continue
            if event is None:
                return
            # Something is sent in any case, or proxies would close a connection that only gets
            # events about other projects and people.
            shown = event_for(event, user_id, project_keys)
            yield f"data: {shown}\n\n" if shown else ": other\n\n"


@router.get("/events", response_class=StreamingResponse)
async def stream_events(user: Staff, session: SessionDep) -> StreamingResponse:
    """Server-sent events that say which ticket changed, or that you have notifications.
    After reconnecting, refetch what you show, because events sent in between are lost."""
    project_keys = await visible_project_keys(session, user)
    # Stops nginx from holding events back.
    headers = {"X-Accel-Buffering": "no"}
    return StreamingResponse(
        event_stream(user.id, project_keys), media_type="text/event-stream", headers=headers
    )
