from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field, SecretStr, StringConstraints

from supportapp.core.types import Name, ShortText
from supportapp.modules.email.models import SignIn, Tls
from supportapp.modules.identity.schemas import Email, FromModel
from supportapp.modules.projects.schemas import ProjectKey

Host = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        max_length=253,
        pattern=r"^([A-Za-z0-9_.-]+|[0-9A-Fa-f:.]+)?$",
    ),
]
Port = Annotated[int, Field(ge=1, le=65535)]
Identifier = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[\w.-]{0,200}$")]


def _printable(value: str) -> str:
    if not value.isprintable():
        raise ValueError("must not contain control characters")
    return value


class MailboxIn(BaseModel):
    """Replaces all settings of a mailbox, except for the secret."""

    address: Email
    name: Annotated[Name, AfterValidator(_printable)]
    is_default: bool = False
    """Used for everything that belongs to no project with a mailbox. The first one always is."""
    project: ProjectKey | None = None
    """Where new tickets go. Required for receiving."""
    accept_unknown: bool = False
    """Lets people without an account open tickets. They become customers."""
    staff_can_reply: bool = False
    """Sends answers by staff to our emails on to the customer. Otherwise they are notes."""

    smtp_host: Annotated[Host, StringConstraints(min_length=1)]
    smtp_port: Port = 587
    smtp_tls: Tls = Tls.STARTTLS
    imap_host: Host = ""
    """Leave empty to only send."""
    imap_port: Port = 993
    imap_tls: Tls = Tls.TLS
    imap_folder: Annotated[ShortText, AfterValidator(_printable)] = "INBOX"

    sign_in: SignIn = SignIn.NONE
    username: Annotated[ShortText, AfterValidator(_printable)] = ""
    """Defaults to the address."""
    tenant_id: Identifier = ""
    client_id: Identifier = ""
    secret: SecretStr | None = None
    """The password, the client secret, or the service account's key as JSON. Without one, the
    stored one is kept, which is refused if servers or sign-in change."""


class MailboxOut(FromModel):
    id: UUID
    address: str
    name: str
    is_default: bool
    project: str | None
    accept_unknown: bool
    staff_can_reply: bool
    smtp_host: str
    smtp_port: int
    smtp_tls: Tls
    imap_host: str
    imap_port: int
    imap_tls: Tls
    imap_folder: str
    sign_in: SignIn
    username: str
    tenant_id: str
    client_id: str
    has_secret: bool
    sending_checked_at: datetime | None
    sending_error: str | None
    """Null if the last attempt worked."""
    receiving_checked_at: datetime | None
    receiving_error: str | None


type MailDirection = Literal["incoming", "outgoing"]


class EmailProblem(BaseModel):
    id: UUID
    direction: MailDirection
    mailbox: str | None
    other: str | None
    """The address of the sender or recipient. Null if it could not be read."""
    subject: str
    reason: str
    created_at: datetime
    next_attempt_at: datetime | None
    """Null if it has been given up."""


class PasswordEmailOptions(BaseModel):
    available: bool
    """Whether there is a mail server, so that password links can be sent."""


class ForgotPassword(BaseModel):
    email: Email
