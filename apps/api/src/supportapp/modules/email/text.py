"""Markdown for emails, and back."""

import re

from bs4 import BeautifulSoup
from markdown_it import MarkdownIt
from markdownify import MarkdownConverter

# An image would be loaded from elsewhere, which tells its owner who reads the email. Without this
# rule, "![name](address)" is a link.
_markdown = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])
_markdown.disable("image")

_PAGE = (
    '<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>'
    '<div style="font-family:system-ui,sans-serif;font-size:15px;line-height:1.5">\n{}</div>'
    "</body></html>\n"
)


def markdown_to_html(text: str) -> str:
    return _PAGE.format(_markdown.render(text))


_URL = re.compile(r"(https?://[^\s<>]+)")
_INLINE = re.compile(
    r"\\(?=[!-/:-@\[-`{-~])"  # a backslash that would escape something
    r"|`"
    r"|\*(?=\S)|(?<=\S)\*"
    r"|(?<![^\W_])_(?=\S)|(?<=\S)_(?![^\W_])"
    r"|~(?=~)|(?<=~)~"
    r"|<(?=[A-Za-z/!?])"
    r"|\](?=[(\[:])"
)
# A title ("#"), and lines below text that would make a title of it.
_BLOCK = re.compile(r"^(\s*)(?=#{1,6}\s|={1,}\s*$|-{2,}\s*$|\+{2,}\s*$)")


def escape_markdown(text: str) -> str:
    """So that Markdown shows the text as it is. Lists, quotes and addresses may stay."""
    parts = _URL.split(text)
    parts[::2] = [_INLINE.sub(lambda match: "\\" + match[0], part) for part in parts[::2]]
    return "".join(parts)


SIGNATURE = "—"
"""Replaces the line that separates a signature by convention: two hyphens and a space."""


def plain_to_markdown(text: str) -> str:
    """Keeps the lines, which Markdown would join."""
    lines = []
    for line in text.split("\n"):
        if line == "-- " or re.fullmatch(r"\s*_{3,}\s*", line):
            lines.append(SIGNATURE if line == "-- " else line.strip())
            continue
        # More than three spaces would make it code.
        line = re.sub(r"^[ \t]{4,}", "   ", line.rstrip())
        bullet = re.match(r"\s*[*+-]\s+", line)
        start = bullet[0] if bullet else ""
        rest = escape_markdown(line[len(start) :])
        lines.append(start + (rest if bullet else _BLOCK.sub(r"\1\\", rest)))
    return "\n".join(
        line + "  " if line and index + 1 < len(lines) and lines[index + 1] else line
        for index, line in enumerate(lines)
    )


MAX_HTML = 1_000_000


class _Converter(MarkdownConverter):
    def convert_img(self, *_: object, **__: object) -> str:
        return ""  # Images in the email are attached. Others are not loaded.


def html_to_markdown(html: str) -> str:
    soup = BeautifulSoup(html[:MAX_HTML], "html.parser")
    for tag in soup(["head", "style", "script", "title", "template", "noscript"]):
        tag.decompose()
    try:
        text = str(_Converter(heading_style="ATX", bullets="-").convert_soup(soup))
    except RecursionError:  # Some newsletters nest hundreds of tables.
        text = plain_to_markdown(soup.get_text("\n"))
    text = text.replace("\xa0", " ")
    text = "\n".join(line if line.strip() else "" for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()
