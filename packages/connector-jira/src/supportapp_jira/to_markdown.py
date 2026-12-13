"""The Atlassian Document Format (ADF) to Markdown.

The result is read by people as well as by `to_adf`, so only characters that would otherwise mean
something are escaped. Nodes that are unknown here keep their text.
"""

import re
import unicodedata
from collections.abc import Iterable
from datetime import UTC, datetime
from itertools import groupby
from typing import Any

from supportapp_jira.to_adf import clean, safe_link

type Node = dict[str, Any]
type _Span = tuple[str, dict[str, str]]
"""Text, and its marks with the address if it is a link. The text of a line break is "\\n"."""

_MAX_DEPTH = 30
_PUNCTUATION = r"!-/:-@\[-`{-~"
_ESCAPED = re.compile(
    r"[`*~]"
    r"|(?<![^\W_])_|_(?![^\W_])"  # but not in snake_case
    rf"|\\(?=[{_PUNCTUATION}]|$)"
    r"|\](?=[(:])"
    r"|<(?=[A-Za-z/!?])"
    r"|&(?=#?\w+;)"
)
_ESCAPED_IN_LINK = re.compile(rf"[\[\]]|{_ESCAPED.pattern}")
_LINE_START = re.compile(
    r"#{1,6}(?=\s|$)"
    r"|[-+](?=\s|$)"
    r"|>"
    r"|(?P<number>\d{1,9})[.)](?=\s|$)"
    r"|=+\s*$"
    r"|[-:|](?=[-:|\s]*$)"
)
# The same addresses are recognised by to_adf and by what shows Markdown in the browser.
_BARE_LINK = re.compile(
    r"https?://[A-Za-z0-9.-]*[A-Za-z0-9](/([A-Za-z0-9/=&%?#.-]*[A-Za-z0-9/=])?)?"
)
_SIMPLE_LINK = re.compile(r"https?://[A-Za-z0-9./=?#:_~,;@!$'+*()-]+")
_MARKS = ("link", "strong", "strike", "em", "code")
_INLINE = {
    "text",
    "hardBreak",
    "mention",
    "emoji",
    "status",
    "date",
    "inlineCard",
    "placeholder",
    "mediaInline",
    "inlineExtension",
}


def to_markdown(document: object) -> str:
    if isinstance(document, str):
        return clean(document).strip()
    if not isinstance(document, dict):
        return ""
    return "\n\n".join(_blocks(_content(document), 0)).strip("\n")


def _content(node: Node) -> list[Node]:
    content = node.get("content")
    return [child for child in content if isinstance(child, dict)] if content else []


def _attribute(node: Node, name: str) -> str:
    attributes = node.get("attrs")
    value = attributes.get(name) if isinstance(attributes, dict) else None
    return clean(str(value)) if value is not None else ""


# Blocks


def _blocks(nodes: Iterable[Node], depth: int) -> list[str]:
    """One text for each block, which can have several lines."""
    result: list[str] = []
    previous = ""
    alternate = False
    for inline, group in groupby(nodes, key=lambda node: node.get("type") in _INLINE):
        if inline:
            if texts := _paragraph(list(group)):
                previous = ""
                result += texts
            continue
        for node in group:
            kind = _list_kind(node)
            # Two lists in a row would become one, unless their markers differ.
            other = kind != "" and kind == previous and not alternate
            if texts := _block(node, depth, other):
                previous, alternate = kind, other
                result += texts
    return result


def _list_kind(node: Node) -> str:
    match node.get("type"):
        case "bulletList" | "taskList" | "decisionList":
            return "bullets"
        case "orderedList":
            return "numbers"
        case _:
            return ""


def _block(node: Node, depth: int, alternate: bool) -> list[str]:
    content = _content(node)
    if depth > _MAX_DEPTH:
        return _paragraph([{"type": "text", "text": _all_text(node)}])
    match node.get("type"):
        case "paragraph" | "caption":
            return _paragraph(content)
        case "heading":
            level = _attribute(node, "level")
            text = _line(_spans(content)).replace("\n", " ")
            text = re.sub(r"(#+)$", r"\\\1", text)  # Would be taken for the end of the heading.
            number = int(level) if re.fullmatch("[1-6]", level) else 1
            return [f"{'#' * number} {text}"] if text else []
        case "codeBlock":
            return [_code_block(content, _attribute(node, "language"))]
        case "rule":
            return ["___" if depth else "---"]  # "- ---" is not a list.
        case "blockquote" | "panel":
            return _quote(_blocks(content, depth + 1))
        case "bulletList" | "decisionList":
            return _list(content, ["*" if alternate else "-"] * len(content), depth)
        case "orderedList":
            order = _attribute(node, "order")
            first = int(order) if re.fullmatch(r"[0-9]{1,8}", order) else 1
            end = ")" if alternate else "."
            return _list(content, [f"{first + i}{end}" for i in range(len(content))], depth)
        case "taskList":
            return _tasks(content, "*" if alternate else "-", depth)
        case "table":
            return _table(content)
        case "expand" | "nestedExpand":
            title = _attribute(node, "title")
            heading = _paragraph([{"type": "text", "text": title, "marks": [{"type": "strong"}]}])
            return heading + _blocks(content, depth + 1)
        case "media":
            return [_line(_spans([node]))]
        case "blockCard" | "embedCard":
            return _paragraph([{**node, "type": "inlineCard"}])
        case _:
            if content:
                return _blocks(content, depth + 1)
            return _paragraph([node])


def _all_text(node: Node) -> str:
    """Without recursion, because the nesting can be as deep as someone likes."""
    texts, waiting = [], [node]
    while waiting:
        current = waiting.pop()
        if text := current.get("text") or _attribute(current, "text"):
            texts.append(clean(str(text)))
        waiting += reversed(_content(current))
    return " ".join(texts)


def _paragraph(nodes: list[Node]) -> list[str]:
    text = _line(_spans(nodes))
    return ["\\\n".join(_escape_start(line) for line in text.split("\n"))] if text else []


def _escape_start(line: str) -> str:
    match = _LINE_START.match(line)
    if not match:
        return line
    number = match["number"] or ""
    return f"{number}\\{line[len(number) :]}"


def _code_block(content: list[Node], language: str) -> str:
    text = "".join(clean(str(node.get("text", ""))) for node in content).replace("\r", "")
    longest = max((len(run) for run in re.findall("`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    language = re.sub(r"[`\s]", "", language)
    return f"{fence}{language}\n{text}\n{fence}" if text else f"{fence}{language}\n{fence}"


def _quote(blocks: list[str]) -> list[str]:
    if not blocks:
        return []
    lines = "\n\n".join(blocks).split("\n")
    return ["\n".join(f"> {line}" if line else ">" for line in lines)]


def _indent(text: str, width: int) -> str:
    lines = text.split("\n")
    return "\n".join([lines[0], *(" " * width + line if line else "" for line in lines[1:])])


def _list(items: list[Node], markers: list[str], depth: int) -> list[str]:
    if not items:
        return []
    written = []
    loose = False
    for item, marker in zip(items, markers, strict=True):
        blocks = _blocks(_content(item), depth + 1)
        if blocks and re.match(r"\[[ xX]\](\s|$)", blocks[0]):
            blocks[0] = "\\" + blocks[0]  # Would be taken for a task.
        # Only such lists can follow a paragraph without an empty line.
        loose = loose or not all(re.match(r"([-*]|1[.)]) \S", block) for block in blocks[1:])
        written.append((marker, blocks))
    if any(
        blocks and re.fullmatch(r"([-*])( \1)+", blocks[0].split("\n")[0]) for _, blocks in written
    ):
        # "- - -" is a line across the page, even if more follows below.
        written = [("+", blocks) for _, blocks in written]
    gap = "\n\n" if loose else "\n"
    return [
        gap.join(
            f"{marker} {_indent(gap.join(blocks), len(marker) + 1)}".rstrip()
            for marker, blocks in written
        )
    ]


def _tasks(items: list[Node], marker: str, depth: int) -> list[str]:
    lines: list[str] = []
    for item in items:
        if item.get("type") == "taskList" and depth <= _MAX_DEPTH:
            # Belongs to the task before it.
            indent = "  " if lines else ""
            for text in _tasks(_content(item), marker, depth + 1):
                lines.append(indent + _indent(text, len(indent)))
            continue
        done = "x" if _attribute(item, "state") == "DONE" else " "
        text = _flat(item)
        lines.append(f"{marker} [{done}] {text}".rstrip())
    return ["\n".join(lines)] if lines else []


def _table(rows: list[Node]) -> list[str]:
    table = []
    for row in rows:
        cells = []
        for cell in _content(row):
            cells.append(_flat(cell).replace("|", "\\|"))
            span = _attribute(cell, "colspan")
            cells += [""] * (min(int(span), 100) - 1 if span.isdigit() else 0)
        if cells:
            table.append(cells)
    if not table:
        return []
    # The first row decides how many columns there are. Others can be shorter.
    width = max(len(row) for row in table)
    table[0] += [""] * (width - len(table[0]))
    lines = ["| " + " | ".join(row) + " |" for row in table]
    return ["\n".join([lines[0], "|" + " --- |" * width, *lines[1:]])]


def _flat(node: Node) -> str:
    """All of it in one line, for tables and tasks."""
    spans: list[_Span] = []
    waiting = [node]
    while waiting:
        current = waiting.pop()
        if current.get("type") in _INLINE or current.get("type") == "media":
            spans += _spans([current])
        elif current.get("type") == "codeBlock":
            spans += [(" ", {}), (_all_text(current).replace("\n", " "), {"code": ""})]
        else:
            if spans and spans[-1][0] != " ":
                spans.append((" ", {}))
            children = _content(current)
            waiting += reversed(children)
            if not children and current is not node:
                spans += _spans([current])
    return _line([(" " if text == "\n" else text, marks) for text, marks in spans])


# Text inside a line


def _spans(nodes: Iterable[Node]) -> list[_Span]:
    spans: list[_Span] = []
    for node in nodes:
        match node.get("type"):
            case "text":
                marks = _marks(node)
                spans.append((clean(str(node.get("text", ""))), marks))
            case "hardBreak":
                spans.append(("\n", {}))
                continue
            case "mention":
                name = _attribute(node, "text").lstrip("@") or "someone"
                spans.append(("@" + name, {}))
            case "emoji":
                spans.append((_attribute(node, "text") or _attribute(node, "shortName"), {}))
            case "date":
                spans.append((_date(_attribute(node, "timestamp")), {}))
            case "inlineCard":
                url = _attribute(node, "url")
                spans.append((url, {"link": url} if safe_link(url) else {}))
            case "media" | "mediaInline":
                name = _attribute(node, "alt") or _attribute(node, "url")
                spans.append((f"[file: {name}]" if name else "[file]", {}))
            case _:
                text = str(node.get("text") or "") or _attribute(node, "text")
                spans.append((clean(text or _all_text(node)), {}))
        text, marks = spans[-1]
        spans[-1] = (re.sub(r"[\r\n\t\x1c-\x1f\x85\u2028\u2029]", " ", text), marks)
    return [span for span in spans if span[0]]


def _marks(node: Node) -> dict[str, str]:
    marks: dict[str, str] = {}
    for mark in node.get("marks") or []:
        kind = mark.get("type") if isinstance(mark, dict) else None
        if kind == "link":
            if url := safe_link(_attribute(mark, "href")):
                marks["link"] = url
        elif kind in _MARKS:
            marks[kind] = ""
    return marks


def _date(timestamp: str) -> str:
    try:
        return datetime.fromtimestamp(int(timestamp) / 1000, UTC).date().isoformat()
    except ValueError, OverflowError, OSError:
        return timestamp


def _line(spans: list[_Span]) -> str:
    """Line breaks stay as they are. The caller decides how to write them."""
    lines: list[list[_Span]] = [[]]
    for span in spans:
        if span[0] == "\n":
            lines.append([])
        else:
            lines[-1].append(span)
    return "\n".join(_write(line) for line in lines).strip("\n")


def _write(spans: list[_Span]) -> str:
    whole = "".join(text for text, _ in spans)
    spans = _cut(spans, len(whole) - len(whole.lstrip()), len(whole.rstrip()))
    text = ""
    for _ in range(3):
        marks = sum(len(marks) for _, marks in spans)
        text = _styled(spans, 0, " ", " ", False)
        if marks == sum(len(marks) for _, marks in spans):
            break
        # A style was given up, so texts that were apart are now one.
    return text


def _is_open(character: str) -> bool:
    """Space or punctuation, where every mark can start or end."""
    return character.isspace() or re.match(f"[{_PUNCTUATION}]", character) is not None


def _is_word(character: str) -> bool:
    return unicodedata.category(character)[0] in "LN"


def _styled(spans: list[_Span], level: int, before: str, after: str, in_stars: bool) -> str:
    """Write the marks from `level` on. `before` and `after` are the characters around it, which
    decide whether `**` means bold there. `in_stars` says that they can be `*`."""
    if level == len(_MARKS):
        special = _ESCAPED_IN_LINK if spans and "link" in spans[0][1] else _ESCAPED
        return special.sub(r"\\\g<0>", "".join(text for text, _ in spans))
    mark = _MARKS[level]
    groups = [
        (value, list(group)) for value, group in groupby(spans, key=lambda span: span[1].get(mark))
    ]
    edges = [before, *("".join(text for text, _ in group) for _, group in groups), after]
    result = []
    for index, (value, group) in enumerate(groups):
        left, right = edges[index][-1], edges[index + 2][0]
        stars = in_stars and (index == 0 or index == len(groups) - 1)
        if value is None:
            stars = stars or (mark == "strong" and len(groups) > 1)
            result.append(_styled(group, level + 1, left, right, stars))
            continue
        whole = edges[index + 1]
        if mark == "code":
            result.append(_code(whole))
            continue
        start = len(whole) - len(whole.lstrip())
        end = len(whole.rstrip())
        if start >= end:
            result.append(whole)
            continue
        group = _cut(group, start, end)
        left = whole[start - 1] if start else left
        right = whole[end] if end < len(whole) else right
        marked = _marked(mark, value, group, level, left, right, stars)
        text = marked or ""
        if marked is None:
            for _, marks in group:
                marks.pop(mark, None)
            text = _styled(group, level + 1, left, right, stars or mark == "strong")
        if mark == "link" and text[0] == "[" and start == 0 and result:
            result[-1] = re.sub(r"!$", r"\!", result[-1])  # Would be taken for an image.
        result.append(whole[:start] + text + whole[end:])
    return "".join(result)


def _marked(
    mark: str, value: str, group: list[_Span], level: int, left: str, right: str, in_stars: bool
) -> str | None:
    """None if Markdown cannot express it here, as for the end of a word. Then only the style is
    lost."""
    if mark == "link":
        text = "".join(text for text, _ in group)
        if text == value and _BARE_LINK.fullmatch(value) and left.isspace() and right.isspace():
            return value
        if text == value and _SIMPLE_LINK.fullmatch(value):
            return f"<{value}>"
        inner = _styled(group, level + 1, "[", "]", False)
        return f"[{inner}]({_address(value)})"
    sign = {"strong": "**", "strike": "~~", "em": "_"}[mark]
    if mark == "em" and not (_is_open(left) and _is_open(right)):
        sign = "*"
        if in_stars or "*" in (left, right):
            return None
    inner = _styled(group, level + 1, sign[0], sign[0], "*" in sign)
    if not _is_word(inner[0]) and not _is_open(left):
        return None
    if not _is_word(inner[-1]) and not _is_open(right):
        return None
    return f"{sign}{inner}{sign}"


def _cut(spans: list[_Span], start: int, end: int) -> list[_Span]:
    """Only the characters from `start` to `end`."""
    result = []
    position = 0
    for text, marks in spans:
        part = text[max(start - position, 0) : max(end - position, 0)]
        if part:
            result.append((part, marks))
        position += len(text)
    return result


def _code(text: str) -> str:
    longest = max((len(run) for run in re.findall("`+", text)), default=0)
    sign = "`" * (longest + 1)
    outer = text[0] + text[-1]
    if "`" in outer or (outer == "  " and text.strip(" ")):
        text = f" {text} "
    return f"{sign}{text}{sign}"


def _address(url: str) -> str:
    """Without characters that would mean something else there."""
    url = re.sub(r"[()`\[\]|]", lambda match: f"%{ord(match[0]):02X}", url)
    return re.sub(r"&(?=#?\w+;)", "&amp;", url)
