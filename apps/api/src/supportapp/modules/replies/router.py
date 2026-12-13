from uuid import UUID

from fastapi import APIRouter, status

from supportapp.core.db import SessionDep
from supportapp.modules.identity.access import Staff
from supportapp.modules.identity.models import User
from supportapp.modules.replies import service
from supportapp.modules.replies.models import CannedReply
from supportapp.modules.replies.schemas import CannedReplyIn, CannedReplyOut, RenderedReply
from supportapp.modules.tickets.access import get_ticket

router = APIRouter(tags=["canned replies"])


def _show(user: User, reply: CannedReply) -> CannedReplyOut:
    return CannedReplyOut(
        id=reply.id,
        title=reply.title,
        body=reply.body,
        is_personal=reply.owner_id is not None,
        project=reply.project.key if reply.project else None,
        can_edit=service.can_edit(user, reply.owner_id, reply.project_id),
    )


@router.get("/canned-replies")
async def list_canned_replies(user: Staff, session: SessionDep) -> list[CannedReplyOut]:
    """Yours, and the shared ones of projects you can see."""
    return [_show(user, reply) for reply in await service.list_replies(session, user)]


@router.post("/canned-replies", status_code=status.HTTP_201_CREATED)
async def create_canned_reply(
    body: CannedReplyIn, user: Staff, session: SessionDep
) -> CannedReplyOut:
    return _show(user, await service.save_reply(session, user, CannedReply(), body))


@router.put("/canned-replies/{reply_id}")
async def replace_canned_reply(
    reply_id: UUID, body: CannedReplyIn, user: Staff, session: SessionDep
) -> CannedReplyOut:
    reply = await service.get_editable(session, user, reply_id)
    return _show(user, await service.save_reply(session, user, reply, body))


@router.delete("/canned-replies/{reply_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_canned_reply(reply_id: UUID, user: Staff, session: SessionDep) -> None:
    await session.delete(await service.get_editable(session, user, reply_id))


@router.get("/tickets/{key}/canned-replies")
async def list_replies_for_ticket(
    key: str, user: Staff, session: SessionDep
) -> list[RenderedReply]:
    """Those that fit the ticket, with its values filled in."""
    ticket = await get_ticket(session, user, key)
    return [
        RenderedReply(
            id=reply.id,
            title=reply.title,
            text=service.render_reply(user, ticket, reply),
            is_personal=reply.owner_id is not None,
        )
        for reply in await service.list_replies(session, user, ticket)
    ]
