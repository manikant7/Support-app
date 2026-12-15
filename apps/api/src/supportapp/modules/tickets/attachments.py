import re
from collections.abc import AsyncGenerator, AsyncIterable
from datetime import UTC, datetime
from urllib.parse import quote
from uuid import UUID, uuid7

import structlog
from fastapi import HTTPException, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.core.config import get_settings
from supportapp.core.storage import get_store
from supportapp.modules.identity.models import User
from supportapp.modules.tickets.access import get_ticket, visible_entries, visible_tickets
from supportapp.modules.tickets.activity import ActivityKind, announce
from supportapp.modules.tickets.models import Attachment, Ticket, Visibility
from supportapp.modules.tickets.service import after_entry, check_entry_allowed

log = structlog.stdlib.get_logger(__name__)

CHUNK_SIZE = 1024 * 1024


def _clean_filename(name: str | None) -> str:
    base = re.split(r"[/\\]", name or "")[-1]
    return "".join(char for char in base if char.isprintable())[-255:].strip() or "file"


async def _read_chunks(file: UploadFile) -> AsyncGenerator[bytes]:
    while chunk := await file.read(CHUNK_SIZE):
        yield chunk


async def add_attachment(
    session: AsyncSession, actor: User, ticket: Ticket, file: UploadFile, visibility: Visibility
) -> Attachment:
    """`ticket` must not be locked, because an upload can take long."""
    return await store_attachment(
        session,
        actor,
        ticket,
        _read_chunks(file),
        filename=file.filename,
        content_type=file.content_type,
        size=file.size or 0,
        visibility=visibility,
    )


async def store_attachment(
    session: AsyncSession,
    actor: User,
    ticket: Ticket,
    content: AsyncIterable[bytes] | bytes,
    *,
    filename: str | None,
    content_type: str | None,
    size: int,
    visibility: Visibility,
    author: User | None = None,
    author_name: str | None = None,
    answers: bool = True,
) -> Attachment:
    """Also for files that were not uploaded. `size` must be right. `author` and `answers` are as
    for `add_comment`."""
    check_entry_allowed(actor, ticket, visibility)
    limit = get_settings().max_attachment_mb
    if size > limit * 1024 * 1024:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"files can be at most {limit} MB")
    now = datetime.now(UTC)
    attachment = Attachment(
        id=uuid7(),
        ticket_id=ticket.id,
        author=author or actor,
        author_name=author_name,
        visibility=visibility,
        filename=_clean_filename(filename),
        content_type=(content_type or "application/octet-stream")[:255],
        size=size,
        created_at=now,
    )
    # Upload first: a stored file without a row is harmless, a row without a file is not.
    if size:
        await get_store().put_async(attachment.storage_path, content)
    else:
        await get_store().put_async(attachment.storage_path, b"")
    ticket = await get_ticket(session, actor, ticket.key, lock=True)
    check_entry_allowed(actor, ticket, visibility)
    await announce(session, ActivityKind.ATTACHED, ticket, actor, attachment)
    await after_entry(session, actor, ticket, visibility, now, answers=answers)
    return attachment


async def get_attachment(session: AsyncSession, user: User, attachment_id: UUID) -> Attachment:
    attachment = await session.scalar(
        select(Attachment)
        .join(Ticket, Ticket.id == Attachment.ticket_id)
        .where(
            Attachment.id == attachment_id,
            visible_entries(user, Attachment),
            visible_tickets(user),
        )
    )
    if attachment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such attachment")
    return attachment


async def download(attachment: Attachment) -> StreamingResponse:
    try:
        result = await get_store().get_async(attachment.storage_path)
    except FileNotFoundError as error:
        log.exception("attachment_file_missing", attachment_id=str(attachment.id))
        raise HTTPException(status.HTTP_404_NOT_FOUND, "the file is missing") from error

    async def chunks() -> AsyncGenerator[bytes]:
        async for chunk in result.stream(min_chunk_size=CHUNK_SIZE):
            yield bytes(chunk)

    # Uploaded files must never run as part of this site, whatever they contain. An <img>
    # still displays an image that is served as an attachment.
    return StreamingResponse(
        chunks(),
        media_type=attachment.content_type if attachment.is_image else "application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(attachment.filename)}",
            "Content-Length": str(attachment.size),
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=3600",
        },
    )
