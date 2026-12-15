import base64
import secrets
from datetime import UTC, datetime
from uuid import UUID, uuid7

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from supportapp.core.jobs import enqueue
from supportapp.core.secrets import encrypt
from supportapp.modules.projects.models import Project
from supportapp.modules.webhooks.models import Delivery, DeliveryError, DeliveryState, Webhook
from supportapp.modules.webhooks.schemas import TEST_EVENT, Payload, WebhookIn, WebhookOut

DELIVER = "webhooks.deliver"


def make_secret() -> str:
    return "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()


async def show_webhooks(session: AsyncSession, webhooks: list[Webhook]) -> list[WebhookOut]:
    rows = await session.execute(select(Project.id, Project.key).order_by(Project.key))
    keys = {str(project_id): key for project_id, key in rows}
    plain = WebhookOut.model_fields.keys() - {"projects"}
    return [
        WebhookOut.model_validate(
            {name: getattr(webhook, name) for name in plain}
            | {"projects": [key for id_, key in keys.items() if id_ in webhook.project_ids]}
        )
        for webhook in webhooks
    ]


async def show_webhook(session: AsyncSession, webhook: Webhook) -> WebhookOut:
    [shown] = await show_webhooks(session, [webhook])
    return shown


async def list_webhooks(session: AsyncSession) -> list[Webhook]:
    return list(await session.scalars(select(Webhook).order_by(Webhook.name, Webhook.id)))


async def get_webhook(session: AsyncSession, webhook_id: UUID, *, lock: bool = False) -> Webhook:
    statement = select(Webhook).where(Webhook.id == webhook_id)
    webhook = await session.scalar(statement.with_for_update() if lock else statement)
    if webhook is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such webhook")
    return webhook


async def save_webhook(session: AsyncSession, webhook: Webhook, data: WebhookIn) -> None:
    """`webhook` is new, or was read with a lock."""
    project_ids = list(
        await session.scalars(select(Project.id).where(Project.key.in_(data.projects)))
    )
    if len(project_ids) != len(set(data.projects)):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "no such project")
    webhook.name = data.name
    webhook.url = data.url
    webhook.events = sorted(set(data.events))
    webhook.project_ids = sorted(str(project_id) for project_id in project_ids)
    webhook.include_internal = data.include_internal
    was_active, webhook.is_active = webhook.is_active, data.is_active
    if data.is_active and not was_active:
        webhook.disabled_reason = None
        forget_failures(webhook)
    session.add(webhook)
    await session.flush()
    if was_active and not data.is_active:
        await give_up_waiting(session, webhook.id)


async def create_webhook(session: AsyncSession, data: WebhookIn) -> tuple[Webhook, str]:
    """With its secret."""
    secret = make_secret()
    webhook = Webhook(secret=encrypt(secret), is_active=False, created_at=datetime.now(UTC))
    await save_webhook(session, webhook, data)
    return webhook, secret


async def replace_secret(session: AsyncSession, webhook: Webhook) -> str:
    """From now on, everything is signed with the new one only."""
    secret = make_secret()
    webhook.secret = encrypt(secret)
    await session.flush()
    return secret


def forget_failures(webhook: Webhook) -> None:
    webhook.failures = 0
    webhook.failing_since = None
    webhook.paused_until = None


async def give_up_waiting(session: AsyncSession, webhook_id: UUID) -> None:
    """After a webhook was switched off. Deliveries that have a job find out by themselves."""
    await session.execute(
        update(Delivery)
        .where(Delivery.webhook_id == webhook_id, Delivery.next_attempt_at.is_not(None))
        .values(state=DeliveryState.FAILED, error=DeliveryError.DISABLED, next_attempt_at=None)
        .execution_options(synchronize_session=False)
    )


# Deliveries


async def _enqueue(session: AsyncSession, webhook_id: UUID, delivery_id: UUID) -> None:
    # One at a time for each webhook, so that a slow receiver keeps no more than one worker busy.
    await enqueue(session, DELIVER, lock=f"webhook-{webhook_id}", delivery_id=str(delivery_id))


async def queue_delivery(
    session: AsyncSession, webhook_id: UUID, payload: Payload, *, ticket_key: str | None = None
) -> Delivery:
    delivery = Delivery(
        webhook_id=webhook_id,
        event_id=payload.id,
        event=payload.type,
        ticket_key=ticket_key,
        body=payload.model_dump_json(),
        state=DeliveryState.PENDING,
        attempts=0,
        detail="",
        created_at=datetime.now(UTC),
    )
    session.add(delivery)
    await session.flush()
    await _enqueue(session, webhook_id, delivery.id)
    return delivery


async def queue_test(session: AsyncSession, webhook: Webhook) -> Delivery:
    """Also works for one that is switched off, and is only tried once."""
    message = {"message": "This is a test."}
    payload = Payload(id=uuid7(), type=TEST_EVENT, timestamp=datetime.now(UTC), data=message)
    return await queue_delivery(session, webhook.id, payload)


async def queue_due_attempts(session: AsyncSession, webhook_id: UUID, limit: int) -> None:
    """Make jobs for deliveries whose time has come."""
    due = await session.scalars(
        select(Delivery)
        .where(Delivery.webhook_id == webhook_id, Delivery.next_attempt_at <= datetime.now(UTC))
        .order_by(Delivery.next_attempt_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    for delivery in list(due):
        delivery.next_attempt_at = None
        await _enqueue(session, webhook_id, delivery.id)


async def send_again(session: AsyncSession, delivery_id: UUID) -> Delivery:
    """Starts afresh, with the same content."""
    delivery = await session.scalar(
        select(Delivery)
        .where(Delivery.id == delivery_id)
        .options(joinedload(Delivery.webhook, innerjoin=True))
        .with_for_update(of=Delivery)
    )
    if delivery is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such delivery")
    if not delivery.webhook.is_active and delivery.event != TEST_EVENT:
        raise HTTPException(status.HTTP_409_CONFLICT, "this webhook is switched off")
    delivery.state = DeliveryState.PENDING
    delivery.attempts = 0
    delivery.error = None
    delivery.next_attempt_at = None
    await session.flush()
    # If there is a job already, the second one finds nothing to do.
    await _enqueue(session, delivery.webhook_id, delivery.id)
    return delivery


async def list_deliveries(
    session: AsyncSession, webhook: Webhook, before: UUID | None, limit: int
) -> list[Delivery]:
    """Latest first."""
    statement = (
        select(Delivery)
        .where(Delivery.webhook_id == webhook.id)
        .order_by(Delivery.id.desc())
        .limit(limit)
    )
    if before:
        statement = statement.where(Delivery.id < before)
    return list(await session.scalars(statement))
