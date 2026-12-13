from uuid import UUID

from procrastinate import RetryStrategy

from supportapp.core.jobs import job_app
from supportapp.modules.webhooks import delivery
from supportapp.modules.webhooks.service import DELIVER


# The retry is only for trouble with the database. A failed request is recorded, and repeated by
# `queue_retries`, because a job that waits would hold back the others of its webhook.
@job_app.task(name=DELIVER, retry=RetryStrategy(max_attempts=3, wait=10))
async def deliver(delivery_id: str) -> None:
    await delivery.deliver(UUID(delivery_id))


@job_app.periodic(cron="* * * * *")
@job_app.task(name="webhooks.queue_retries", lock="webhooks.queue_retries")
async def queue_retries(timestamp: int) -> None:
    await delivery.queue_retries()


@job_app.periodic(cron="47 2 * * *")
@job_app.task(name="webhooks.delete_old_deliveries")
async def delete_old_deliveries(timestamp: int) -> None:
    await delivery.delete_old_deliveries()
