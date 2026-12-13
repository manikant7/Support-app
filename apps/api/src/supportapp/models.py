"""Imports every table. Anything that uses the database must import this, because tables refer
to each other across modules."""

from supportapp.modules.catalog import models as catalog
from supportapp.modules.email import models as email
from supportapp.modules.identity import models as identity
from supportapp.modules.kb import models as kb
from supportapp.modules.notifications import models as notifications
from supportapp.modules.projects import models as projects
from supportapp.modules.sla import models as sla
from supportapp.modules.system import models as system
from supportapp.modules.tickets import models as tickets

__all__ = [
    "catalog",
    "email",
    "identity",
    "kb",
    "notifications",
    "projects",
    "sla",
    "system",
    "tickets",
]
