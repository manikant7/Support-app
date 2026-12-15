"""Sends deliveries, and decides what happens after a failure."""

import asyncio
import base64
import contextlib
import hashlib
import hmac
import random
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from uuid import UUID

import httpx
from sqlalchemy import delete, or_, select
from sqlalchemy.orm import joinedload

from supportapp.core.db import transaction
from supportapp.core.outbound import BlockedAddressError, outbound_client
from supportapp.core.secrets import SecretUnreadableError, decrypt
from supportapp.modules.webhooks.models import (
    Delivery,
    DeliveryError,
    DeliveryState,
    DisabledReason,
    Webhook,
)
from supportapp.modules.webhooks.schemas import TEST_EVENT
from supportapp.modules.webhooks.service import (
    forget_failures,
    give_up_waiting,
    queue_due_attempts,
)

# After each attempt but the last. About 22 hours in total.
RETRY_AFTER = [
    timedelta(minutes=1),
    timedelta(minutes=5),
    timedelta(minutes=15),
    timedelta(hours=1),
    timedelta(hours=3),
    timedelta(hours=6),
    timedelta(hours=12),
]
RETRY_STATUSES = {408, 429}
"""Besides everything from 500."""
ATTEMPT_SECONDS = 15
READ_SECONDS = 5
MAX_DETAIL_BYTES = 2000
PAUSE_AFTER_FAILURES = 3
PAUSE = timedelta(minutes=1)
DISABLE_AFTER = timedelta(days=3)
DISABLE_AFTER_FAILURES = 10
"""So that a webhook which is rarely used is not judged by a few bad moments."""
KEEP_DELIVERIES = timedelta(days=30)
BATCH_SIZE = 500


@dataclass(frozen=True, slots=True)
class Answer:
    status_code: int | None = None
    error: DeliveryError | None = None
    detail: str = ""
    duration_ms: int = 0

    @property
    def is_worth_retrying(self) -> bool:
        if self.error in (DeliveryError.CONNECTION, DeliveryError.TIMEOUT):
            return True
        code = self.status_code or 0
        return code >= 500 or code in RETRY_STATUSES


def sign(secret: str, event_id: str, timestamp: int, body: bytes) -> str:
    key = base64.b64decode(secret.removeprefix("whsec_"))
    content = f"{event_id}.{timestamp}.".encode() + body
    digest = hmac.new(key, content, hashlib.sha256).digest()
    return "v1," + base64.b64encode(digest).decode()


async def _read_beginning(response: httpx.Response) -> str:
    """Only a little, whatever the receiver sends, and only for a short time."""
    if response.headers.get("content-encoding", "identity") != "identity":
        return ""  # A little could become a lot when it is unpacked.
    content = b""
    # The status is known already, and that is what counts.
    with contextlib.suppress(TimeoutError, httpx.HTTPError):
        async with asyncio.timeout(READ_SECONDS):
            async for chunk in response.aiter_raw():
                content += chunk
                if len(content) >= MAX_DETAIL_BYTES:
                    break
    text = content[:MAX_DETAIL_BYTES].decode("utf-8", "replace")
    return "".join(char for char in text if char.isprintable() or char in "\n\t")


async def _request(url: str, headers: dict[str, str], body: bytes) -> Answer:
    async with (
        outbound_client() as client,
        client.stream("POST", url, content=body, headers=headers) as response,
    ):
        return Answer(
            status_code=response.status_code,
            error=None if response.is_success else DeliveryError.STATUS,
            detail=await _read_beginning(response),
        )


async def send(url: str, secret: str, event_id: UUID, body: bytes) -> Answer:
    timestamp = int(time.time())
    headers = {
        "content-type": "application/json",
        "user-agent": f"support-app/{version('supportapp')}",
        "accept-encoding": "identity",
        "webhook-id": str(event_id),
        "webhook-timestamp": str(timestamp),
        "webhook-signature": sign(secret, str(event_id), timestamp, body),
    }
    started = time.monotonic()
    try:
        # The client's own limits are for each part, so a receiver could keep it busy for long.
        async with asyncio.timeout(ATTEMPT_SECONDS):
            answer = await _request(url, headers, body)
    except BlockedAddressError:
        answer = Answer(error=DeliveryError.BLOCKED)
    except TimeoutError, httpx.TimeoutException:
        answer = Answer(error=DeliveryError.TIMEOUT)
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as error:
        # For example a certificate that is not valid, or a host name that cannot be one.
        answer = Answer(error=DeliveryError.CONNECTION, detail=str(error)[:500])
    return replace(answer, duration_ms=round((time.monotonic() - started) * 1000))


def _record_failure(webhook: Webhook, delivery: Delivery, answer: Answer, now: datetime) -> None:
    """Decides when to try again, and whether to go on with this webhook at all."""
    is_test = delivery.event == TEST_EVENT
    if not is_test and webhook.is_active:
        webhook.failures += 1
        webhook.failing_since = webhook.failing_since or now
        if answer.is_worth_retrying and webhook.failures >= PAUSE_AFTER_FAILURES:
            webhook.paused_until = now + PAUSE
        is_hopeless = webhook.failing_since <= now - DISABLE_AFTER
        if answer.status_code == httpx.codes.GONE:
            webhook.disabled_reason = DisabledReason.GONE
        elif is_hopeless and webhook.failures >= DISABLE_AFTER_FAILURES:
            webhook.disabled_reason = DisabledReason.FAILING
        webhook.is_active = webhook.disabled_reason is None
    is_last = delivery.attempts > len(RETRY_AFTER)
    if is_test or is_last or not answer.is_worth_retrying or not webhook.is_active:
        delivery.state = DeliveryState.FAILED
    else:
        # Not all at the same moment.
        wait = RETRY_AFTER[delivery.attempts - 1] * random.uniform(1, 1.1)  # noqa: S311
        delivery.next_attempt_at = now + wait


async def _prepare(delivery_id: UUID) -> tuple[str, str, UUID, bytes] | None:
    """What to send, or None if nothing is to be sent now."""
    async with transaction() as session:
        delivery = await session.scalar(
            select(Delivery)
            .where(Delivery.id == delivery_id)
            .options(joinedload(Delivery.webhook, innerjoin=True))
            .with_for_update(of=Delivery)
        )
        if delivery is None or delivery.state is not DeliveryState.PENDING:
            return None
        webhook = delivery.webhook
        if delivery.event != TEST_EVENT:
            if not webhook.is_active:
                delivery.state = DeliveryState.FAILED
                delivery.error = DeliveryError.DISABLED
                return None
            if webhook.paused_until and webhook.paused_until > datetime.now(UTC):
                delivery.next_attempt_at = webhook.paused_until
                return None
        try:
            secret = decrypt(webhook.secret)
        except SecretUnreadableError:
            delivery.state = DeliveryState.FAILED
            delivery.error = DeliveryError.SECRET
            return None
        return webhook.url, secret, delivery.event_id, delivery.body.encode()


async def deliver(delivery_id: UUID) -> None:
    """If a worker dies in between, the same is sent again. Receivers notice by its ID."""
    prepared = await _prepare(delivery_id)
    if prepared is None:
        return
    # No transaction is open while waiting for the receiver.
    answer = await send(*prepared)
    async with transaction() as session:
        delivery = await session.scalar(
            select(Delivery)
            .where(Delivery.id == delivery_id)
            .options(joinedload(Delivery.webhook, innerjoin=True))
            .with_for_update()
        )
        if delivery is None or delivery.state is not DeliveryState.PENDING:
            return
        webhook = delivery.webhook
        now = datetime.now(UTC)
        delivery.attempts += 1
        delivery.attempted_at = now
        delivery.duration_ms = answer.duration_ms
        delivery.status_code = answer.status_code
        delivery.error = answer.error
        delivery.detail = answer.detail
        delivery.next_attempt_at = None
        if answer.error is None:
            delivery.state = DeliveryState.DELIVERED
            forget_failures(webhook)
            return
        _record_failure(webhook, delivery, answer, now)
        if not webhook.is_active:
            await session.flush()
            await give_up_waiting(session, webhook.id)


async def queue_retries() -> None:
    """One webhook after the other, so that the backlog of one does not delay the others."""
    async with transaction() as session:
        webhook_ids = list(
            await session.scalars(
                select(Webhook.id).where(
                    Webhook.is_active,
                    or_(Webhook.paused_until.is_(None), Webhook.paused_until <= datetime.now(UTC)),
                )
            )
        )
    for webhook_id in webhook_ids:
        async with transaction() as session:
            await queue_due_attempts(session, webhook_id, BATCH_SIZE)


async def delete_old_deliveries() -> None:
    before = datetime.now(UTC) - KEEP_DELIVERIES
    while True:
        async with transaction() as session:
            old = select(Delivery.id).where(Delivery.created_at < before).limit(BATCH_SIZE)
            deleted = await session.scalars(
                delete(Delivery).where(Delivery.id.in_(old)).returning(Delivery.id)
            )
            if len(deleted.all()) < BATCH_SIZE:
                return
