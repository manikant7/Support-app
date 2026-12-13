import structlog

from supportapp.core.db import transaction
from supportapp.core.jobs import job_app
from supportapp.modules.system import service

log = structlog.stdlib.get_logger(__name__)


@job_app.periodic(cron="* * * * *")
@job_app.task(name="system.heartbeat")
async def heartbeat(timestamp: int) -> None:
    """Prove that jobs are scheduled, picked up and able to write to the database."""
    async with transaction() as session:
        await service.record_heartbeat(session)


@job_app.periodic(cron="* * * * *")
@job_app.task(name="system.retry_stalled_jobs")
async def retry_stalled_jobs(timestamp: int) -> None:
    """Requeue jobs whose worker died before finishing them."""
    for job in await job_app.job_manager.get_stalled_jobs():
        log.warning("retrying_stalled_job", job_id=job.id, task=job.task_name)
        await job_app.job_manager.retry_job(job)
