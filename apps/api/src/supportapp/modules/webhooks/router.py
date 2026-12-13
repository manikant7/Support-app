from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from supportapp.core.db import SessionDep
from supportapp.modules.identity.access import Admin
from supportapp.modules.webhooks import service
from supportapp.modules.webhooks.schemas import (
    DeliveryOut,
    Payload,
    WebhookIn,
    WebhookOut,
    WebhookSecret,
)

router = APIRouter(tags=["webhooks"])
# Never called here. This describes the requests in the documentation of the API.
callbacks = APIRouter()


@callbacks.post("{$request.body#/url}")
async def receive_event(body: Payload) -> None:
    """What the address receives.

    The headers `webhook-id`, `webhook-timestamp` and `webhook-signature` prove that it comes from
    here. See https://www.standardwebhooks.com, which has libraries for checking them.

    Answer with a status from 200 to 299 within 15 seconds. After 408, 429, a status from 500, or no
    answer, the same is sent again for about a day. After 410, the webhook is switched off."""


@router.get("/webhooks")
async def list_webhooks(_: Admin, session: SessionDep) -> list[WebhookOut]:
    return await service.show_webhooks(session, await service.list_webhooks(session))


@router.post("/webhooks", status_code=status.HTTP_201_CREATED, callbacks=callbacks.routes)
async def create_webhook(body: WebhookIn, _: Admin, session: SessionDep) -> WebhookSecret:
    webhook, secret = await service.create_webhook(session, body)
    return WebhookSecret(webhook=await service.show_webhook(session, webhook), secret=secret)


@router.put("/webhooks/{webhook_id}")
async def replace_webhook(
    webhook_id: UUID, body: WebhookIn, _: Admin, session: SessionDep
) -> WebhookOut:
    """The secret stays."""
    webhook = await service.get_webhook(session, webhook_id, lock=True)
    await service.save_webhook(session, webhook, body)
    return await service.show_webhook(session, webhook)


@router.delete("/webhooks/{webhook_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_webhook(webhook_id: UUID, _: Admin, session: SessionDep) -> None:
    await session.delete(await service.get_webhook(session, webhook_id))


@router.post("/webhooks/{webhook_id}/secret")
async def replace_webhook_secret(webhook_id: UUID, _: Admin, session: SessionDep) -> WebhookSecret:
    """The old secret is not used any more from this moment."""
    webhook = await service.get_webhook(session, webhook_id, lock=True)
    secret = await service.replace_secret(session, webhook)
    return WebhookSecret(webhook=await service.show_webhook(session, webhook), secret=secret)


@router.post("/webhooks/{webhook_id}/test", status_code=status.HTTP_202_ACCEPTED)
async def test_webhook(webhook_id: UUID, _: Admin, session: SessionDep) -> DeliveryOut:
    """Sends an event of the type "webhook.test". The deliveries show what came of it."""
    webhook = await service.get_webhook(session, webhook_id)
    return DeliveryOut.model_validate(await service.queue_test(session, webhook))


@router.get("/webhooks/{webhook_id}/deliveries")
async def list_webhook_deliveries(
    webhook_id: UUID,
    _: Admin,
    session: SessionDep,
    before: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[DeliveryOut]:
    """Of the last 30 days, latest first. Pass the last ID as `before` to get the next ones."""
    webhook = await service.get_webhook(session, webhook_id)
    rows = await service.list_deliveries(session, webhook, before, limit)
    return [DeliveryOut.model_validate(row) for row in rows]


@router.post("/webhook-deliveries/{delivery_id}/send", status_code=status.HTTP_202_ACCEPTED)
async def send_webhook_delivery_again(
    delivery_id: UUID, _: Admin, session: SessionDep
) -> DeliveryOut:
    """The same event with the same ID and content."""
    return DeliveryOut.model_validate(await service.send_again(session, delivery_id))
