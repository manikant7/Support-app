"""Imports everything that reacts to changes of tickets. Anything that changes tickets must import
this, or those changes have no effects. See `modules/tickets/activity.py`."""

from supportapp.modules.email import notices as email
from supportapp.modules.notifications import subscriber as notifications

__all__ = ["email", "notifications"]
