"""Texts with placeholders such as {{ticket.key}}, for automation and canned replies.

There is no expression language. Values come from customers too, so they are inserted as plain text:
they cannot add links, formatting or further placeholders.
"""

import re
from collections.abc import Mapping
from typing import Annotated

from pydantic import AfterValidator

from supportapp.core.types import Name, RequiredLongText
from supportapp.modules.tickets.models import Ticket

MAX_LENGTH = 10_000
PLACEHOLDERS = (
    "ticket.key",
    "ticket.title",
    "ticket.status",
    "ticket.type",
    "project.name",
    "requester.name",
    "customer.name",
    "assignee.name",
    "team.name",
)
_PLACEHOLDER = re.compile(r"\{\{\s*([^{}]*?)\s*\}\}")
# Invisible, and keeps the characters around it from being recognised as an address or a mention.
_JOINER = "\u2060"


def ticket_values(ticket: Ticket) -> dict[str, str]:
    """By placeholder. The ticket's relations must be loaded."""
    return {
        "ticket.key": ticket.key,
        "ticket.title": ticket.title,
        "ticket.status": ticket.status.name,
        "ticket.type": ticket.type.name,
        "project.name": ticket.project.name,
        "requester.name": ticket.requester.name,
        "customer.name": ticket.customer_org.name if ticket.customer_org else "",
        "assignee.name": ticket.assignee.name if ticket.assignee else "",
        "team.name": ticket.team.name if ticket.team else "",
    }


def check_template(text: str, *more: str) -> str:
    """Refuse placeholders that do not exist. `more` are allowed in addition."""
    for name in _PLACEHOLDER.findall(text):
        if name not in PLACEHOLDERS and name not in more:
            raise ValueError(f"there is no placeholder {{{{{name}}}}}")
    if "{{" in _PLACEHOLDER.sub("", text):
        raise ValueError("a placeholder is not closed")
    if len(text) > MAX_LENGTH:
        raise ValueError(f"must have at most {MAX_LENGTH} characters")
    return text


def escape_markdown(value: str) -> str:
    """Text that looks the same when it is shown as Markdown, on one line."""
    value = " ".join(value.split())
    value = re.sub(r"([\\`*_\[\]<>~|])|&(?=#|\w+;)", r"\\\g<0>", value)
    # These have a meaning only at the start of a line.
    value = re.sub(r"^(\d{0,9})(?=[-+=#.)])", r"\1\\", value)
    # Addresses become links without any formatting, even if their characters are escaped.
    value = re.sub(r"/(?=/)", f"/{_JOINER}", value)
    return re.sub(r"@|www(?=\.)", rf"\g<0>{_JOINER}", value, flags=re.IGNORECASE)


def render(text: str, values: Mapping[str, str], *, markdown: bool = True) -> str:
    """Without `markdown`, the result is one line of plain text. What has no value is left out."""

    def insert(match: re.Match[str]) -> str:
        value = values.get(match[1], "")
        return escape_markdown(value) if markdown else value

    result = _PLACEHOLDER.sub(insert, text)
    return result if markdown else " ".join(result.split())


TemplateText = Annotated[RequiredLongText, AfterValidator(check_template)]
TemplateLine = Annotated[Name, AfterValidator(check_template)]
