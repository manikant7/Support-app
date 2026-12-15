"""Values and texts, as ServiceNow stores them and as we do."""

import re
from datetime import UTC, date, datetime

from markdown_it import MarkdownIt
from markdownify import markdownify

from supportapp_connectors import FieldKind, FieldValue, RemoteRejected
from supportapp_servicenow.schema import HTML_TYPES, Column

_TIME = "%Y-%m-%d %H:%M:%S"
_HTML_BLOCK = re.compile(r"\[code\](.*?)\[/code\]", re.IGNORECASE | re.DOTALL)
_HTML_MARK = re.compile(r"\[(/?code)\]", re.IGNORECASE)
_INVISIBLE = re.compile(r"<(script|style)\b.*?(</\1\s*>|$)", re.IGNORECASE | re.DOTALL)
_SYS_ID = re.compile(r"[0-9A-Za-z_-]{1,32}")
_markdown = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])


def is_sys_id(value: str) -> bool:
    return _SYS_ID.fullmatch(value) is not None


def format_time(value: datetime) -> str:
    return value.astimezone(UTC).strftime(_TIME)


def parse_time(value: str) -> datetime:
    return datetime.strptime(value, _TIME).replace(tzinfo=UTC)


def from_html(html: str) -> str:
    return markdownify(_INVISIBLE.sub("", html), heading_style="ATX", bullets="-").strip()


def from_journal(text: str) -> str:
    """Journals are plain text, apart from HTML in [code] tags."""
    text = _HTML_BLOCK.sub(lambda match: from_html(match[1]), text)
    return text.replace("\r\n", "\n")


def to_journal(markdown: str) -> str:
    """Markdown is readable as it is. The space stops ServiceNow from running the text as HTML."""
    return _HTML_MARK.sub(r"[ \1]", markdown)


def decode(column: Column, value: str) -> FieldValue:
    kind = column.field.kind
    if kind is FieldKind.BOOLEAN:
        return value in ("true", "1")
    if not value:
        return None
    try:
        match kind:
            case FieldKind.NUMBER:
                return int(value) if re.fullmatch(r"-?\d+", value) else float(value)
            case FieldKind.DATETIME:
                return parse_time(value).isoformat()
            case FieldKind.DATE:
                return date.fromisoformat(value[:10]).isoformat()
            case FieldKind.MARKDOWN if column.type in HTML_TYPES:
                return from_html(value) or None
            case _:
                return value.replace("\r\n", "\n")
    except ValueError:
        return None


def _shorten(value: str, length: int) -> str:
    """ServiceNow cuts longer texts off without saying so."""
    return value if len(value) <= length else value[: length - 1] + "…"


def encode(column: Column, value: FieldValue) -> str:
    field = column.field
    if value is None:
        return ""
    try:
        match field.kind:
            case FieldKind.CHOICE:
                # ServiceNow would store anything.
                if value in [choice.id for choice in field.choices]:
                    return str(value)
            case FieldKind.BOOLEAN:
                if isinstance(value, bool):
                    return "true" if value else "false"
            case FieldKind.NUMBER:
                if isinstance(value, int | float) and not isinstance(value, bool):
                    return str(value)
            case FieldKind.PERSON:
                if isinstance(value, str) and is_sys_id(value):
                    return value
            case FieldKind.DATE:
                return date.fromisoformat(str(value)).isoformat()
            case FieldKind.DATETIME:
                time = datetime.fromisoformat(str(value))
                if time.tzinfo is not None:
                    return format_time(time)
            case FieldKind.MARKDOWN if column.type in HTML_TYPES:
                return str(_markdown.render(str(value))).strip()
            case _:
                return _shorten(str(value), column.max_length)
    except ValueError:
        pass
    raise RemoteRejected(f'{field.name} cannot be set to "{str(value)[:100]}"')
