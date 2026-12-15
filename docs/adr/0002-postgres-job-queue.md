# 2. Keep the job queue in PostgreSQL

**Status:** accepted

**Context.** A ticket change often needs follow-up work, such as syncing to Jira. With a separate
broker, a crash between saving the ticket and queuing the job loses the job.

**Decision.** Use Procrastinate, which stores jobs in PostgreSQL. `core.jobs.enqueue` inserts the
job in the same transaction as the data change.

**Consequences**
- A job exists exactly when its change was committed, and there is no Redis to run.
- Jobs run at least once. If a worker dies, its jobs are queued again, so tasks must be safe to
  repeat.
- The worker uses LISTEN/NOTIFY. It must not connect through a pooler in transaction mode.
- Our first migration contains a copy of Procrastinate's schema. Upgrading the library may need a
  migration of ours; check its release notes.
- The database carries more load. Load tests from M4 will show whether the queue must move.
