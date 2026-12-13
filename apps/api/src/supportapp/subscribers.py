"""Imports everything that reacts to changes of tickets. Anything that changes tickets must import
this, or those changes have no effects. See `modules/tickets/activity.py`."""

from supportapp.modules.automation import subscriber as automation
from supportapp.modules.webhooks import subscriber as webhooks

__all__: list[str] = ["automation", "webhooks"]
