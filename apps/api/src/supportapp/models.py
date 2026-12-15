"""Imports every table. Anything that uses the database must import this, because tables refer
to each other across modules."""

from supportapp.modules.automation import models as automation
from supportapp.modules.catalog import models as catalog
from supportapp.modules.email import models as email
from supportapp.modules.identity import models as identity
from supportapp.modules.integrations import models as integrations
from supportapp.modules.kb import models as kb
from supportapp.modules.notifications import models as notifications
from supportapp.modules.projects import models as projects
from supportapp.modules.replies import models as replies
from supportapp.modules.sla import models as sla
from supportapp.modules.system import models as system
from supportapp.modules.tickets import models as tickets
from supportapp.modules.webhooks import models as webhooks

__all__ = [
    "automation",
    "catalog",
    "email",
    "identity",
    "integrations",
    "kb",
    "notifications",
    "projects",
    "replies",
    "sla",
    "system",
    "tickets",
    "webhooks",
]
