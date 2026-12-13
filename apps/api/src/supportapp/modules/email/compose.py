"""Builds the messages that are sent."""

import re
import secrets
from datetime import UTC, datetime
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP

from supportapp.modules.email.models import Mailbox, OutgoingKind
from supportapp.modules.email.text import markdown_to_html

MESSAGE_ID = re.compile(r"<[!-;=?-~]{1,390}>")
"""Printable ASCII only, so it can be repeated in a header."""
MAX_REFERENCES = 10
# The default of 78 would break long Message-IDs apart.
_POLICY = SMTP.clone(max_line_length=998)
_THREAD = "<thread."


def new_message_id(address: str) -> str:
    try:
        domain = address.rpartition("@")[2].encode("idna").decode()
    except UnicodeError:
        domain = "support-app.invalid"
    return f"<{secrets.token_urlsafe(24)}@{domain}>"


def thread_id(message_id: str) -> str:
    """A name for the start of a conversation that is as secret as its first message. Some servers
    replace the Message-ID, but not this, and answers repeat it."""
    return _THREAD + message_id[1:]


def own_message_id(reference: str) -> str:
    return "<" + reference.removeprefix(_THREAD) if reference.startswith(_THREAD) else reference


def one_line(text: str, limit: int) -> str:
    """For headers, where a line break would start another header."""
    clean = "".join(char if char.isprintable() else " " for char in text)
    return " ".join(clean.split())[:limit].strip()


def build_message(
    mailbox: Mailbox,
    *,
    recipient: str,
    recipient_name: str,
    kind: OutgoingKind,
    message_id: str,
    subject: str,
    body: str,
    earlier: list[str],
) -> EmailMessage:
    """`earlier` is the Message-IDs of the conversation with this recipient, oldest first."""
    message = EmailMessage(_POLICY)
    message["From"] = _address(mailbox.name, mailbox.address)
    message["To"] = _address(recipient_name, recipient)
    message["Subject"] = one_line(subject, 300)
    message["Date"] = datetime.now(UTC)
    message["Message-ID"] = message_id
    if earlier:
        message["In-Reply-To"] = earlier[-1]
        message["References"] = " ".join([*earlier[:1], *earlier[1:][-MAX_REFERENCES:]])
    else:
        message["References"] = thread_id(message_id)
    # Asks others not to answer automatically.
    message["Auto-Submitted"] = (
        "auto-replied" if kind is OutgoingKind.CONFIRMATION else "auto-generated"
    )
    message["X-Auto-Response-Suppress"] = "All"
    message.set_content(body)
    message.add_alternative(markdown_to_html(body), subtype="html")
    return message


def _address(name: str, address: str) -> Address:
    local, _, domain = address.rpartition("@")
    return Address(one_line(name, 200), local, domain)
