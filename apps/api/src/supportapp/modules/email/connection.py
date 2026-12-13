"""Connections to mail servers. Everything here blocks, so it must run in a thread."""

import binascii
import imaplib
import re
import smtplib
import socket
import ssl
from collections.abc import Generator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import date, datetime
from email.message import EmailMessage
from urllib.parse import urlsplit

from supportapp.core.config import get_settings
from supportapp.core.outbound import is_allowed
from supportapp.modules.email.models import Tls

TIMEOUT_SECONDS = 30
FETCH_BATCH = 500
# In English, whatever the locale is.
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()  # noqa: SIM905


class MailServerError(Exception):
    """The server could not be used. The text is for administrators, and holds no secrets."""


class RejectedError(Exception):
    """The server works, but refused this message."""

    def __init__(self, reason: str, *, permanent: bool) -> None:
        super().__init__(reason)
        self.permanent = permanent


@dataclass(frozen=True, slots=True)
class Server:
    host: str
    port: int
    tls: Tls


@dataclass(frozen=True, slots=True)
class Login:
    username: str
    password: str | None = field(default=None, repr=False)
    token: str | None = field(default=None, repr=False)
    """An OAuth access token, which is used instead of the password."""

    @property
    def xoauth2(self) -> str:
        return f"user={self.username}\x01auth=Bearer {self.token}\x01\x01"

    def redact(self, text: str) -> str:
        """Some servers repeat what they were sent."""
        for secret in (self.password, self.token):
            if secret:
                text = text.replace(secret, "***")
        return text


def _connect(host: str, port: int, timeout: float) -> socket.socket:
    """Connects to exactly the address that was checked, so that a second DNS answer cannot lead
    elsewhere."""
    found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = list(dict.fromkeys(str(info[4][0]) for info in found))
    if not addresses or not all(is_allowed(address) for address in addresses):
        raise MailServerError(f"{host} is not an allowed address")
    for address in addresses:
        try:
            return socket.create_connection((address, port), timeout)
        except OSError:
            if address == addresses[-1]:
                raise
    raise AssertionError("unreachable")


class _Smtp(smtplib.SMTP):
    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        return _connect(host, port, timeout)


class _SmtpTls(smtplib.SMTP_SSL):
    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        return self.context.wrap_socket(_connect(host, port, timeout), server_hostname=host)


class _Imap(imaplib.IMAP4):
    def _create_socket(self, timeout: float) -> socket.socket:
        return _connect(self.host, self.port, timeout)


class _ImapTls(imaplib.IMAP4_SSL):
    def _create_socket(self, timeout: float) -> socket.socket:
        raw = _connect(self.host, self.port, timeout)
        wrapped: socket.socket = self.ssl_context.wrap_socket(raw, server_hostname=self.host)
        return wrapped


def _text(reply: object) -> str:
    text = reply.decode("utf-8", "replace") if isinstance(reply, bytes) else str(reply)
    return " ".join(text.split())[:500]


def _explain(error: Exception, server: Server) -> str:
    where = f"{server.host}:{server.port}"
    match error:
        case MailServerError():
            return str(error)
        case smtplib.SMTPAuthenticationError():
            return f"{where} refused the sign-in: {error.smtp_code} {_text(error.smtp_error)}"
        case smtplib.SMTPResponseException():
            return f"{where} answered: {error.smtp_code} {_text(error.smtp_error)}"
        case smtplib.SMTPServerDisconnected() if "timed out" in str(error):
            return f"{where} did not answer in time"
        case smtplib.SMTPServerDisconnected():
            return f"{where} closed the connection"
        case smtplib.SMTPException() | imaplib.IMAP4.error():
            return f"{where}: {_text(error)}"
        case ssl.SSLCertVerificationError():
            return f"the certificate of {where} is not valid: {_text(error.verify_message)}"
        case ssl.SSLError():
            return f"no encrypted connection to {where}: is this the right port and encryption?"
        case TimeoutError():
            return f"{where} did not answer in time"
        case socket.gaierror():
            return f"{server.host} cannot be found"
        case UnicodeError():
            return "the server cannot be given the characters of this name, password or folder"
        case _:
            return f"no connection to {where}: {_text(error)}"


@contextmanager
def _explained(server: Server, login: Login) -> Generator[None]:
    try:
        yield
    except (smtplib.SMTPException, imaplib.IMAP4.error, OSError, UnicodeError) as error:
        raise MailServerError(login.redact(_explain(error, server))) from None
    except MailServerError as error:
        raise MailServerError(login.redact(str(error))) from None


# SMTP


@contextmanager
def _smtp(server: Server, login: Login, timeout: float) -> Generator[smtplib.SMTP]:
    context = ssl.create_default_context()
    name = urlsplit(get_settings().public_url).hostname or "localhost"
    if server.tls is Tls.TLS:
        client: smtplib.SMTP = _SmtpTls(
            server.host, server.port, name, timeout=timeout, context=context
        )
    else:
        client = _Smtp(server.host, server.port, name, timeout=timeout)
    try:
        if server.tls is Tls.STARTTLS:
            client.starttls(context=context)
        client.ehlo_or_helo_if_needed()
        if login.token:
            # A refusal comes as a challenge with details, which is answered with nothing.
            client.auth("XOAUTH2", lambda challenge=None: "" if challenge else login.xoauth2)
        elif login.password:
            client.login(login.username, login.password)
        yield client
    finally:
        with suppress(smtplib.SMTPException, OSError):
            client.quit()
        client.close()


def check_smtp(server: Server, login: Login, sender: str, timeout: float) -> None:
    """Signs in and asks whether it may use this sender, without sending anything."""
    with _explained(server, login), _smtp(server, login, timeout) as client:
        code, reply = client.mail(sender)
        if code != 250:
            raise smtplib.SMTPSenderRefused(code, reply, sender)
        client.rset()


def send(server: Server, login: Login, message: EmailMessage, sender: str, recipient: str) -> None:
    """Raises MailServerError if the server or its settings are the problem, and RejectedError if
    it is this message."""
    rejected: RejectedError | None = None
    with _explained(server, login), _smtp(server, login, TIMEOUT_SECONDS) as client:
        try:
            client.send_message(message, sender, [recipient])
        except smtplib.SMTPRecipientsRefused as error:
            code, reply = error.recipients[recipient]
            rejected = RejectedError(f"{code} {_text(reply)}", permanent=code >= 500)
        except smtplib.SMTPDataError as error:
            rejected = RejectedError(
                f"{error.smtp_code} {_text(error.smtp_error)}", permanent=error.smtp_code >= 500
            )
        except smtplib.SMTPNotSupportedError as error:
            rejected = RejectedError(_text(error), permanent=True)
    if rejected:
        raise rejected


# IMAP


def _encode_folder(name: str) -> str:
    """IMAP's own version of UTF-7."""

    def encode(match: re.Match[str]) -> str:
        data = binascii.b2a_base64(match[0].encode("utf-16-be"), newline=False).decode()
        return "&" + data.rstrip("=").replace("/", ",") + "-"

    return re.sub(r"[^\x20-\x7e]+", encode, name.replace("&", "&-"))


_FETCHED = re.compile(rb"UID (\d+)")
_SIZE = re.compile(rb"RFC822\.SIZE (\d+)")


class Imap:
    """A folder of a mailbox that has been opened."""

    def __init__(self, client: imaplib.IMAP4, server: Server, login: Login) -> None:
        self._client = client
        self._server = server
        self._login = login
        self.uid_validity = 0
        self.uid_next = 0

    @classmethod
    def open(
        cls,
        server: Server,
        login: Login,
        folder: str,
        *,
        readonly: bool = False,
        timeout: float = TIMEOUT_SECONDS,
    ) -> Imap:
        with _explained(server, login):
            context = ssl.create_default_context()
            client: imaplib.IMAP4 = (
                _ImapTls(server.host, server.port, timeout=timeout, ssl_context=context)
                if server.tls is Tls.TLS
                else _Imap(server.host, server.port, timeout)
            )
            opened = cls(client, server, login)
            try:
                if server.tls is Tls.STARTTLS:
                    client.starttls(context)
                opened._sign_in()
                opened._select(folder, readonly)
            except BaseException:
                opened.close()
                raise
            return opened

    def _sign_in(self) -> None:
        client, login = self._client, self._login
        if login.token:
            client.authenticate(
                "XOAUTH2", lambda challenge: b"" if challenge else login.xoauth2.encode()
            )
        elif "AUTH=PLAIN" in client.capabilities:
            plain = f"\0{login.username}\0{login.password}".encode()
            client.authenticate("PLAIN", lambda _: plain)
        else:
            client.login(login.username, login.password or "")

    def _select(self, folder: str, readonly: bool) -> None:
        # Always quoted, because older versions of imaplib do not do it.
        name = _encode_folder(folder).replace("\\", "\\\\").replace('"', '\\"')
        kind, data = self._client.select(f'"{name}"', readonly)
        if kind != "OK":
            raise MailServerError(f"the folder {folder} cannot be opened: {_text(data[0])}")
        self.uid_validity = self._number("UIDVALIDITY")
        self.uid_next = self._number("UIDNEXT")
        if not self.uid_validity:
            raise MailServerError("the server does not number its messages (UIDVALIDITY)")

    def _number(self, name: str) -> int:
        value = self._client.response(name)[1][0]
        return int(value) if isinstance(value, bytes) and value.isdigit() else 0

    def _command(self, name: str, *arguments: str) -> list[bytes | tuple[bytes, bytes]]:
        with _explained(self._server, self._login):
            kind, data = self._client.uid(name, *arguments)
            if kind != "OK":
                raise MailServerError(f"{self._server.host} answered: {_text(data[0])}")
            return [item for item in data if item is not None]

    def _search(self, *criteria: str) -> list[int]:
        return sorted(
            {int(uid) for line in self._command("SEARCH", *criteria)
             if isinstance(line, bytes) for uid in line.split() if uid.isdigit()}
        )  # fmt: skip

    def uids_after(self, last: int) -> list[int]:
        # The range always includes the last message, even if it has been seen before.
        return [uid for uid in self._search("UID", f"{last + 1}:*") if uid > last]

    def uids_since(self, start: datetime) -> list[int]:
        """Messages that arrived since then, according to the server."""
        # One day earlier because of time zones.
        day = date.fromordinal(start.date().toordinal() - 1)
        uids = self._search("SINCE", f"{day.day:02}-{MONTHS[day.month - 1]}-{day.year}")
        arrived = []
        for index in range(0, len(uids), FETCH_BATCH):
            batch = ",".join(map(str, uids[index : index + FETCH_BATCH]))
            for item in self._command("FETCH", batch, "(UID INTERNALDATE)"):
                line = item if isinstance(item, bytes) else item[0]
                uid, at = _FETCHED.search(line), imaplib.Internaldate2tuple(line)
                # In local time, which is what the standard library returns.
                if uid and at and datetime(*at[:6]).astimezone() >= start:
                    arrived.append(int(uid[1]))
        return sorted(arrived)

    def size(self, uid: int) -> int | None:
        """None if the message no longer exists."""
        for item in self._command("FETCH", str(uid), "(UID RFC822.SIZE)"):
            line = item if isinstance(item, bytes) else item[0]
            found, size = _FETCHED.search(line), _SIZE.search(line)
            if found and size and int(found[1]) == uid:
                return int(size[1])
        return None

    def fetch(self, uid: int, limit: int) -> bytes | None:
        """The first `limit` bytes of a message. Does not mark it as read."""
        for item in self._command("FETCH", str(uid), f"(UID BODY.PEEK[]<0.{limit}>)"):
            if isinstance(item, tuple):
                return item[1]
        return None

    def mark_read(self, uid: int) -> None:
        """Only for people who look into the mailbox, so it does not matter if it fails."""
        with suppress(MailServerError):
            self._command("STORE", str(uid), "+FLAGS.SILENT", r"(\Seen)")

    def close(self) -> None:
        with suppress(imaplib.IMAP4.error, OSError):
            self._client.logout()
        with suppress(OSError):
            self._client.shutdown()


def check_imap(server: Server, login: Login, folder: str, timeout: float) -> None:
    Imap.open(server, login, folder, readonly=True, timeout=timeout).close()
