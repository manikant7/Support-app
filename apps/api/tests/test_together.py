"""Features that meet: one event reaches automation, email, notifications and webhooks."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from conftest import World
from supportapp.core.db import transaction
from supportapp.core.jobs import job_app
from supportapp.modules.email.models import Mailbox, OutgoingEmail
from supportapp.modules.identity.models import User
from supportapp.modules.webhooks.models import WebhookDelivery

import supportapp.worker  # noqa: F401  isort: skip - registers every task


async def add_mailbox(world: World) -> None:
    body = {
        "address": "support@example.com",
        "name": "Support",
        "is_default": True,
        "smtp_host": "127.0.0.1",
        "smtp_port": 1,
        "smtp_tls": "none",
    }
    response = await world["admin"].post("/api/v1/email/mailboxes", json=body)
    assert response.status_code == 201, response.text


async def run_jobs(*names: str) -> None:
    """Run what is queued, but do not contact a mail server or webhook."""
    async with transaction() as session:
        rows = await session.execute(
            select(*[_jobs.c[name] for name in ("id", "task_name", "args")])
            .where(_jobs.c.status == "todo", _jobs.c.task_name.in_(names))
            .order_by(_jobs.c.id)
        )
        jobs = list(rows)
        await session.execute(_jobs.delete().where(_jobs.c.id.in_([job.id for job in jobs])))
    for job in jobs:
        await job_app.tasks[job.task_name](**job.args)


async def emails() -> list[tuple[str, str, str]]:
    async with transaction() as session:
        rows = await session.execute(
            select(User.name, OutgoingEmail.subject, OutgoingEmail.body)
            .join(User, User.id == OutgoingEmail.recipient_id)
            .order_by(OutgoingEmail.created_at, OutgoingEmail.id)
        )
        return [(name, subject, body) for name, subject, body in rows]
