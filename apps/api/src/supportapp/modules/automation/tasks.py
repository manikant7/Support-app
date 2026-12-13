from procrastinate import RetryStrategy

from supportapp.core.jobs import job_app
from supportapp.modules.automation import runner, timed


# Only for trouble with the database. A failing action is recorded instead.
@job_app.task(
    name=runner.RUN_RULES, retry=RetryStrategy(max_attempts=5, wait=10, exponential_wait=3)
)
async def run_rules(pending_id: str) -> None:
    await runner.run_pending(pending_id)


@job_app.periodic(cron="*/5 * * * *")
@job_app.task(name="automation.check_times", lock="automation.check_times")
async def check_times(timestamp: int) -> None:
    """Find tickets that have been in a state for as long as a rule waits."""
    await timed.queue_due()


@job_app.periodic(cron="37 2 * * *")
@job_app.task(name="automation.delete_old_runs")
async def delete_old_runs(timestamp: int) -> None:
    await runner.delete_old_runs()
