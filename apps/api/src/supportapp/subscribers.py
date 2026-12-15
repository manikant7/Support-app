"""Imports everything that reacts to changes of tickets. Anything that changes tickets must import
this, or those changes have no effects. See `modules/tickets/activity.py`."""

from supportapp.modules.automation import subscriber as automation
from supportapp.modules.email import notices as email
from supportapp.modules.integrations import subscriber as integrations
from supportapp.modules.notifications import subscriber as notifications
from supportapp.modules.webhooks import subscriber as webhooks

__all__ = ["automation", "email", "integrations", "notifications", "webhooks"]
