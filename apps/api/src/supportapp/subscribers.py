"""Imports everything that reacts to changes of tickets. Anything that changes tickets must import
this, or those changes have no effects. See `modules/tickets/activity.py`."""

from supportapp.modules.integrations import subscriber as integrations

__all__ = ["integrations"]
