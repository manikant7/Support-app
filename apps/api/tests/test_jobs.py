import pytest
from sqlalchemy import text

from supportapp.core.db import transaction
from supportapp.core.jobs import enqueue, job_app
from supportapp.modules.system import service
from supportapp.modules.system.tasks import heartbeat, retry_stalled_jobs


async def _queued_jobs() -> int:
    async with job_app.open_async():
        return len(list(await job_app.job_manager.list_jobs_async()))


async def test_job_is_queued_when_the_transaction_commits() -> None:
    async with transaction() as session:
        await enqueue(session, heartbeat, timestamp=0)
        assert await _queued_jobs() == 0, "job visible before commit"

    assert await _queued_jobs() == 1


async def test_job_is_discarded_when_the_transaction_rolls_back() -> None:
    with pytest.raises(RuntimeError, match="boom"):
        async with transaction() as session:
            await enqueue(session, heartbeat, timestamp=0)
            raise RuntimeError("boom")

    assert await _queued_jobs() == 0


async def test_worker_runs_a_queued_job() -> None:
    async with transaction() as session:
        await enqueue(session, heartbeat, timestamp=0)

    async with job_app.open_async():
        await job_app.run_worker_async(wait=False, install_signal_handlers=False)

    assert (await service.get_status()).worker == "ok"


async def test_job_of_a_dead_worker_is_queued_again() -> None:
    async with transaction() as session:
        await enqueue(session, heartbeat, timestamp=0)
        # The state left behind when a worker is killed and its record is pruned.
        await session.execute(text("UPDATE procrastinate_jobs SET status = 'doing'"))

    async with job_app.open_async():
        await retry_stalled_jobs(timestamp=0)
        jobs = list(await job_app.job_manager.list_jobs_async())

    assert [job.status for job in jobs] == ["todo"]
