from uuid import uuid7

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.core.config import get_settings
from supportapp.modules.identity.schemas import Ref
from supportapp.modules.tickets.activity import Activity, ActivityKind, subscribe
from supportapp.modules.tickets.mentions import plain_mentions
from supportapp.modules.tickets.models import Attachment, Comment, Ticket, Visibility
from supportapp.modules.webhooks.models import Webhook
from supportapp.modules.webhooks.schemas import (
    AttachmentPayload,
    ChangePayload,
    CommentPayload,
    EventData,
    EventKind,
    Payload,
    TicketPayload,
)
from supportapp.modules.webhooks.service import queue_delivery

_KINDS = {
    ActivityKind.CREATED: EventKind.TICKET_CREATED,
    ActivityKind.CHANGED: EventKind.TICKET_CHANGED,
    ActivityKind.COMMENTED: EventKind.COMMENT_CREATED,
    ActivityKind.ATTACHED: EventKind.ATTACHMENT_CREATED,
}


def _show_ticket(ticket: Ticket) -> TicketPayload:
    values = {
        name: getattr(ticket, name)
        for name in TicketPayload.model_fields
        if name not in ("url", "project")
    }
    values |= {
        "url": f"{get_settings().public_url}/agent/tickets/{ticket.key}",
        "project": ticket.project.key,
    }
    return TicketPayload.model_validate(values, from_attributes=True)


def build_payload(activity: Activity) -> Payload:
    kind, entry = _KINDS[activity.kind], activity.entry
    data = EventData(
        ticket=_show_ticket(activity.ticket),
        actor=Ref.model_validate(activity.actor),
        origin=activity.origin,
    )
    if isinstance(entry, Comment):
        data.comment = CommentPayload.model_validate(entry, from_attributes=True)
        data.comment.body = plain_mentions(data.comment.body)
    elif isinstance(entry, Attachment):
        data.attachment = AttachmentPayload.model_validate(entry, from_attributes=True)
    elif kind is EventKind.TICKET_CHANGED:
        empty: dict[str, str | None] = {"old_id": None, "new_id": None}
        data.changes = [ChangePayload.model_validate(empty | change) for change in entry.changes]
    return Payload(id=uuid7(), type=kind, timestamp=entry.created_at, data=data)


@subscribe
async def queue_deliveries(session: AsyncSession, activity: Activity) -> None:
    """The payload is made now, so that every attempt sends the same."""
    if activity.is_import:
        return
    statement = (
        select(Webhook.id)
        .where(
            Webhook.is_active,
            Webhook.events.contains([_KINDS[activity.kind].value]),
            or_(
                Webhook.project_ids == [],
                Webhook.project_ids.contains([str(activity.ticket.project_id)]),
            ),
        )
        .order_by(Webhook.id)
    )
    if getattr(activity.entry, "visibility", None) is Visibility.INTERNAL:
        statement = statement.where(Webhook.include_internal)
    webhook_ids = list(await session.scalars(statement))
    if webhook_ids:
        payload = build_payload(activity)
        for webhook_id in webhook_ids:
            await queue_delivery(session, webhook_id, payload, ticket_key=activity.ticket.key)
