"""Reads received messages. Nothing in them can be relied on: every part may be missing, wrong or
made to cause trouble."""

import binascii
import email
import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from email.header import decode_header
from email.message import Message
from email.utils import getaddresses

from pydantic import TypeAdapter, ValidationError

from supportapp.modules.email.compose import MESSAGE_ID, one_line
from supportapp.modules.email.text import html_to_markdown, plain_to_markdown
from supportapp.modules.identity.schemas import Email

# Smaller pictures inside the text are almost always logos and icons of a signature.
MIN_INLINE_IMAGE = 8 * 1024
MAX_DEPTH = 40
MAX_IDS = 50
_SIGNATURES = {
    "application/pgp-signature",
    "application/pkcs7-signature",
    "application/x-pkcs7-signature",
}
_EMAIL = TypeAdapter[str](Email)

# What is sent under these names is in truth often a larger character set.
_CHARSETS = {
    "ascii": "cp1252",
    "us-ascii": "cp1252",
    "iso-8859-1": "cp1252",
    "latin1": "cp1252",
    "latin-1": "cp1252",
    "iso-8859-9": "cp1254",
    "gb2312": "gb18030",
    "gbk": "gb18030",
    "shift_jis": "cp932",
    "shift-jis": "cp932",
    "x-sjis": "cp932",
    "iso-2022-jp": "iso2022_jp_ext",
    "ks_c_5601-1987": "cp949",
    "euc-kr": "cp949",
    "windows-31j": "cp932",
}


@dataclass(frozen=True, slots=True)
class File:
    name: str
    content_type: str
    content: bytes = field(repr=False)
    inline: bool
    """A picture inside the text."""


@dataclass(frozen=True, slots=True)
class Received:
    message_id: str
    """With angle brackets, or a hash of the message if it has no usable one."""
    references: list[str]
    """What it answers, nearest first."""
    sender: str | None
    """None if there is no usable address."""
    sender_name: str
    subject: str
    text: str
    """Markdown."""
    files: list[File]
    automatic: str | None
    """Why no person sent this to us, if that is so."""
    bounced: list[str]
    """Message-IDs that a mail server could not deliver."""


def _decode_japanese(data: bytes) -> str:
    """Mail programs use characters such as a 1 in a circle, which this character set does not have.
    Its successor does, under the same numbers."""
    return data.replace(b"\x1b$B", b"\x1b$(Q").decode("iso2022_jp_2004")


def decode_bytes(data: bytes, charset: str | None) -> str:
    name = (charset or "").strip().strip("\"'").lower()
    codec = _CHARSETS.get(name, name) or "cp1252"
    # Text that is valid UTF-8 is UTF-8, whatever it claims to be, except for these.
    ambiguous = name.startswith(("iso-2022", "utf-7", "utf-16", "utf-32", "hz"))
    for candidate in [codec] if ambiguous else ["utf-8", codec]:
        try:
            return data.decode(candidate).replace("\x00", "")
        except UnicodeError, LookupError:
            continue
    try:
        if name == "iso-2022-jp":
            return _decode_japanese(data).replace("\x00", "")
        return data.decode(codec, "replace").replace("\x00", "")
    except UnicodeError, LookupError:
        return data.decode("cp1252", "replace").replace("\x00", "")


def _raw_header(message: Message, name: str) -> str:
    """The standard library replaces raw bytes with question marks."""
    for found, value in message.raw_items():
        if found.lower() == name.lower():
            return str(value)
    return ""


def decode_text_header(value: object) -> str:
    """Encoded words become text. Raw bytes, which are not allowed but happen, too."""
    raw = str(value or "")
    if any("\udc80" <= char <= "\udcff" for char in raw):
        raw = decode_bytes(raw.encode("utf-8", "surrogateescape"), None)
    try:
        parts = decode_header(raw)
    except ValueError, LookupError, binascii.Error, email.errors.MessageError:
        return raw
    text = ""
    for data, charset in parts:
        text += data if isinstance(data, str) else decode_bytes(data, charset or "ascii")
    return text.replace("\x00", "")


def _sender(message: Message) -> tuple[str | None, str]:
    raw = " ".join(_raw_header(message, "From").split())[:2000]
    found = [pair for pair in getaddresses([raw]) if pair[1]]
    name, address = found[0] if found else ("", "")
    if not address and (match := re.search(r"<([^<>\s]+@[^<>\s]+)>", raw)):
        name, address = raw[: match.start()], match[1]
    try:
        address = _EMAIL.validate_python(decode_text_header(address))
    except ValidationError:
        return None, ""
    name = one_line(decode_text_header(name).strip().strip("\"'"), 200)
    return address, name or address.partition("@")[0][:200]


def _references(message: Message) -> list[str]:
    parent = MESSAGE_ID.findall(str(message.get("In-Reply-To", "")))[:1]
    chain = MESSAGE_ID.findall(" ".join(map(str, message.get_all("References", []))))
    return list(dict.fromkeys(parent + chain[::-1]))[:MAX_IDS]


def _header(message: Message, name: str) -> str:
    return " ".join(str(message.get(name, "")).lower().split())


def _automatic(message: Message, sender: str | None, own: Iterable[str]) -> str | None:
    """`own` is the addresses of our mailboxes."""
    if sender is None:
        return "it has no usable sender"
    if sender in own:
        return "it comes from one of our own addresses"
    if _header(message, "Return-Path") in ("<>", "< >"):
        return "it is a message from a mail server"
    if sender.partition("@")[0] in ("mailer-daemon", "postmaster"):
        return "it is a message from a mail server"
    if message.get_content_type() == "multipart/report":
        return "it is a message from a mail server"
    submitted = _header(message, "Auto-Submitted").partition(";")[0].strip()
    if submitted not in ("", "no"):
        return "it was sent automatically"
    if any(message.get(name) for name in ("X-Autoreply", "X-Autorespond", "X-Auto-Reply")):
        return "it is an automatic answer"
    if _header(message, "Precedence") in ("bulk", "junk", "auto_reply"):
        return "it was sent automatically"
    list_id = _header(message, "List-Id")
    # A shared address is often a group that passes email on to its mailbox. That is for us.
    for_us = any(address.replace("@", ".") in list_id for address in own)
    if (list_id or _header(message, "Precedence") == "list") and not for_us:
        return "it was sent to a mailing list"
    return None


def _bounced(message: Message) -> list[str]:
    """Only if delivery was given up, not if it is merely late."""
    if message.get_content_type() != "multipart/report" and _header(message, "Return-Path") != "<>":
        return []
    failed, found = False, []
    for part in message.walk():
        if part.get_content_type() == "message/delivery-status":
            failed = failed or any(_header(block, "Action") == "failed" for block in part.walk())
        elif part.get_content_type() == "text/rfc822-headers":
            original = email.message_from_bytes(_content(part))
            found += MESSAGE_ID.findall(str(original.get("Message-ID", "")))
        elif part is not message:
            found += MESSAGE_ID.findall(str(part.get("Message-ID", "")))
    return found if failed else []


def _content(part: Message) -> bytes:
    payload = part.get_payload(decode=True)
    return payload if isinstance(payload, bytes) else b""


def _unflow(text: str, delete_space: bool) -> str:
    """Lines that end with a space continue (RFC 3676)."""
    lines: list[str] = []
    depth_before, flows = 0, False
    for line in text.split("\n"):
        content = line.lstrip(">")
        depth = len(line) - len(content)
        content = content.removeprefix(" ")
        signature = content == "-- "
        if flows and depth == depth_before and not signature:
            lines[-1] += content
        else:
            lines.append((">" * depth + " " if depth else "") + content)
        flows = content.endswith(" ") and not signature
        if flows and delete_space:
            lines[-1] = lines[-1][:-1]
        depth_before = depth
    return "\n".join(lines)


def _parameter(part: Message, name: str) -> str:
    value = part.get_param(name)
    return str(value).lower() if isinstance(value, str) else ""


def _text_of(part: Message) -> str:
    text = decode_bytes(_content(part), part.get_content_charset())
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if part.get_content_subtype() == "html":
        return html_to_markdown(text)
    if _parameter(part, "format") == "flowed":
        text = _unflow(text, _parameter(part, "delsp") == "yes")
    return plain_to_markdown(text).strip()


def _filename(part: Message) -> str:
    try:
        name = part.get_filename()
    except LookupError, UnicodeError, ValueError, TypeError:
        name = None
    return one_line(decode_text_header(name), 255)


class _Reader:
    def __init__(self) -> None:
        self.files: list[File] = []

    def text(self, part: Message, depth: int = 0) -> str:
        """The text in this part. Its files are collected."""
        kind = part.get_content_type()
        if depth > MAX_DEPTH:
            return ""
        if part.is_multipart() and part.get_content_maintype() != "message":
            children = [child for child in part.get_payload() if isinstance(child, Message)]
            texts = [(child, self.text(child, depth + 1)) for child in children]
            if kind != "multipart/alternative":
                return "\n\n".join(text for _, text in texts if text)
            # The same several times. Plain text needs no guessing.
            plain = [text for child, text in texts if text and self._is_plain(child)]
            return (plain or [text for _, text in texts if text] or [""])[0]
        name = _filename(part)
        attached = part.get_content_disposition() == "attachment"
        if kind in ("text/plain", "text/html") and not attached and not name:
            return _text_of(part)
        self._add(part, kind, name, attached)
        return ""

    @staticmethod
    def _is_plain(part: Message) -> bool:
        return not any(child.get_content_type() == "text/html" for child in part.walk())

    def _add(self, part: Message, kind: str, name: str, attached: bool) -> None:
        if kind in _SIGNATURES or kind == "text/x-amp-html":
            return
        if part.get_content_maintype() == "message":
            payload = part.get_payload()
            inner = payload[0] if isinstance(payload, list) and payload else None
            if isinstance(inner, Message):
                content = inner.as_bytes()
                subject = one_line(decode_text_header(inner.get("Subject")), 100)
                name = name or f"{subject or 'message'}.eml"
            else:
                content = _content(part)
        else:
            content = _content(part)
        if not content:
            return
        is_image = part.get_content_maintype() == "image"
        inline = is_image and (not attached or part.get("Content-ID") is not None)
        if inline and len(content) < MIN_INLINE_IMAGE:
            return
        name = name or {"text/calendar": "invitation.ics"}.get(
            kind, f"{'image' if is_image else 'file'}.{_extension(kind)}"
        )
        self.files.append(File(name, kind, content, inline))


def _extension(kind: str) -> str:
    subtype = kind.partition("/")[2].removeprefix("x-").partition("+")[0]
    return subtype if re.fullmatch(r"[a-z0-9]{1,8}", subtype) else "bin"


def parse(raw: bytes, own: Iterable[str]) -> Received:
    """`own` is the addresses of our mailboxes."""
    message = email.message_from_bytes(raw)
    sender, sender_name = _sender(message)
    ids = MESSAGE_ID.findall(str(message.get("Message-ID", "")))
    reader = _Reader()
    text = reader.text(message)
    return Received(
        message_id=ids[0] if ids else "sha256:" + hashlib.sha256(raw).hexdigest(),
        references=_references(message),
        sender=sender,
        sender_name=sender_name,
        subject=one_line(decode_text_header(_raw_header(message, "Subject")), 300),
        text=text,
        files=reader.files,
        automatic=_automatic(message, sender, own),
        bounced=_bounced(message),
    )
