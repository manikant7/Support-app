"""What is sent to other systems, and how it is recognised there."""

import re
from uuid import UUID

from supportapp.modules.integrations.values import MAX_TEXT, clean_text, shorten
from supportapp.modules.tickets.mentions import plain_mentions
from supportapp.modules.tickets.models import Comment


def marker(item_id: UUID) -> str:
    """Stored with what we create there, so that it is found again if the answer was lost."""
    return f"support-app-{item_id.hex}"


def outgoing_body(body: str) -> str:
    """Every longer text that people wrote here passes through this before it is sent."""
    return plain_mentions(body)


def outgoing_comment(comment: Comment) -> str:
    """With the author's name, because there all comments come from one account. `comment` must
    have its author loaded."""
    name = re.sub(r"([\\`*_\[\]<>#|~&!])", r"\\\1", comment.author_name or comment.author.name)
    return f"**{name}:**\n\n{outgoing_body(comment.body)}"


def incoming_comment(body: str) -> str:
    """Mentions are only made here, so one that was copied from here is only a name."""
    return shorten(clean_text(plain_mentions(body)), MAX_TEXT) or "…"
