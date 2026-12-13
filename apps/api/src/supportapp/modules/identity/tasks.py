from supportapp.core.db import transaction
from supportapp.core.jobs import job_app
from supportapp.modules.identity import auth


@job_app.periodic(cron="17 * * * *")
@job_app.task(name="identity.delete_expired")
async def delete_expired(timestamp: int) -> None:
    async with transaction() as session:
        await auth.delete_expired(session)
