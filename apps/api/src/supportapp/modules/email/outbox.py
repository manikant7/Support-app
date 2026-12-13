"""How other modules send email."""

from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.modules.identity.models import User
from supportapp.modules.tickets.models import Ticket


async def queue_email(
    session: AsyncSession, recipient: User, subject: str, body: str, *, ticket: Ticket | None = None
) -> None:
    """Send an email once the transaction has committed. `body` is Markdown.

    An email about a ticket belongs to its thread, and comes from the address of its project. Does
    nothing if no mail server is set up, or the recipient cannot receive email."""
