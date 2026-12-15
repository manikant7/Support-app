"""Markdown to the Atlassian Document Format (ADF), which Jira uses for texts of several lines.

Jira refuses a whole document if one node is somewhere it may not be. So what ADF does not allow in
a place is written there in a simpler way. Text is never left out.
"""

import re
from collections.abc import Callable, Iterable
from typing import Any
from urllib.parse import urlsplit

from markdown_it import MarkdownIt
from markdown_it.rules_block import StateBlock, blockquote, list_block
from markdown_it.tree import SyntaxTreeNode

type Node = dict[str, Any]
type _Rule = Callable[[StateBlock, int, int, bool], bool]

_MAX_LEVEL = 14  # A list and each of its items are one level each.
_NOT_TEXT = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]")
_TASK = re.compile(r"\[([ xX])\](?:\s+|$)")
_BARE_LINK = re.compile(r"https?://[A-Za-z0-9][^\s<>\"'`*|\\\[\](){}]*[A-Za-z0-9/=#&_~-]")
_STYLES = {"strong": "strong", "em": "em", "s": "strike"}


def clean(text: str) -> str:
    """Without characters that JSON, Jira or a database cannot hold."""
    return _NOT_TEXT.sub("", text)


def safe_link(url: object) -> str | None:
    """The address if it may be a link: only web pages and email."""
    if not isinstance(url, str) or re.search(r"[\s\x00-\x1f<>\\]", url):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme in ("http", "https"):
        return url if host and "%" not in host else None
    return url if parts.scheme == "mailto" and parts.path else None


def _limited(rule: _Rule) -> _Rule:
    """Text that is nested deeper than anyone writes stays as it is. markdown-it would drop it."""

    def limited(state: StateBlock, start: int, end: int, silent: bool) -> bool:
        return state.level < _MAX_LEVEL and rule(state, start, end, silent)

    return limited


def _create_parser() -> MarkdownIt:
    parser = MarkdownIt("commonmark", {"html": False, "maxNesting": _MAX_LEVEL + 6})
    parser.enable(["table", "strikethrough"])
    # "[ERROR]: disk full" in a log would be a definition and disappear.
    parser.disable("reference")
    parser.block.ruler.at(
        "blockquote",
        _limited(blockquote),
        {"alt": ["paragraph", "reference", "blockquote", "list"]},
    )
    parser.block.ruler.at(
        "list", _limited(list_block), {"alt": ["paragraph", "reference", "blockquote"]}
    )
    return parser


_parser = _create_parser()


def to_adf(markdown: str) -> Node:
    tree = SyntaxTreeNode(_parser.parse(clean(markdown)))
    return {"type": "doc", "version": 1, "content": _Writer().blocks(tree.children, "doc")}


def _text(text: str, marks: dict[str, Node]) -> Node:
    if "code" in marks:
        # Jira refuses code that is also bold, for example.
        marks = {name: mark for name, mark in marks.items() if name in ("code", "link")}
    node: Node = {"type": "text", "text": text}
    if marks:
        node["marks"] = list(marks.values())
    return node


def _paragraph(content: list[Node]) -> Node:
    return {"type": "paragraph", "content": content}


class _Writer:
    def __init__(self) -> None:
        self.tasks = 0

    def task_id(self) -> str:
        """Unique in the document. The same each time, so that nothing changes without a reason."""
        self.tasks += 1
        return f"task-{self.tasks}"

    def blocks(self, nodes: Iterable[SyntaxTreeNode], parent: str) -> list[Node]:
        """`parent` is doc, blockquote or listItem, which allow less and less."""
        return [block for node in nodes for block in self.block(node, parent)]

    def block(self, node: SyntaxTreeNode, parent: str) -> list[Node]:
        match node.type:
            case "paragraph":
                content = self.inline(node)
                return [_paragraph(content)] if content else []
            case "heading" if parent == "doc":
                content = self.inline(node)
                attributes = {"level": int(node.tag[1])}
                heading = {"type": "heading", "attrs": attributes, "content": content}
                return [heading] if content else []
            case "heading":
                content = self.inline(node, {"strong": {"type": "strong"}})
                return [_paragraph(content)] if content else []
            case "bullet_list" | "ordered_list":
                return [self.list_or_tasks(node, parent)]
            case "blockquote":
                if parent != "doc":
                    return self.blocks(node.children, parent)
                content = self.blocks(node.children, "blockquote")
                return [{"type": "blockquote", "content": content}] if content else []
            case "fence" | "code_block":
                return [self.code(node)]
            case "hr":
                return [{"type": "rule"}] if parent == "doc" else []
            case "table":
                return self.table(node, parent)
            case _:
                return [_paragraph([_text(node.content, {})])] if node.content else []

    def code(self, node: SyntaxTreeNode) -> Node:
        block: Node = {"type": "codeBlock"}
        if language := node.info.split(maxsplit=1)[:1]:
            block["attrs"] = {"language": language[0]}
        if text := node.content.removesuffix("\n"):
            block["content"] = [_text(text, {})]
        return block

    def list_or_tasks(self, node: SyntaxTreeNode, parent: str) -> Node:
        if parent != "blockquote" and self.is_task_list(node):
            return self.task_list(node)
        content = [
            {
                "type": "listItem",
                # An item must not be empty.
                "content": self.blocks(item.children, "listItem") or [{"type": "paragraph"}],
            }
            for item in node.children
        ]
        if node.type == "bullet_list":
            return {"type": "bulletList", "content": content}
        start = int(node.attrs.get("start", 1))
        return {"type": "orderedList", "attrs": {"order": start}, "content": content}

    def is_task_list(self, node: SyntaxTreeNode) -> bool:
        """Tasks in ADF are one line each, with nothing but more tasks below."""
        return node.type == "bullet_list" and all(
            item.children
            and item.children[0].type == "paragraph"
            and _TASK.match(item.children[0].children[0].content)
            and all(self.is_task_list(child) for child in item.children[1:])
            for item in node.children
        )

    def task_list(self, node: SyntaxTreeNode) -> Node:
        tasks: Node = {"type": "taskList", "attrs": {"localId": self.task_id()}, "content": []}
        for item in node.children:
            content = self.inline(item.children[0])
            first = content[0]["text"]
            state = "TODO" if first[1] == " " else "DONE"
            first = first[3:].lstrip()
            content = [{**content[0], "text": first}, *content[1:]] if first else content[1:]
            attributes = {"localId": self.task_id(), "state": state}
            while content and content[0]["type"] == "hardBreak":
                content.pop(0)
            tasks["content"].append({"type": "taskItem", "attrs": attributes, "content": content})
            tasks["content"] += [self.task_list(child) for child in item.children[1:]]
        return tasks

    def table(self, node: SyntaxTreeNode, parent: str) -> list[Node]:
        rows = [row for part in node.children for row in part.children]
        if parent != "doc":
            lines = []
            for row in rows:
                line: list[Node] = []
                for cell in row.children:
                    content = self.inline(cell)
                    line += [_text(" | ", {}), *content] if line and content else content
                if line:
                    lines.append(_paragraph(line))
            return lines
        content = [
            {
                "type": "tableRow",
                "content": [
                    {
                        "type": "tableHeader" if cell.type == "th" else "tableCell",
                        "content": [_paragraph(self.inline(cell))],
                    }
                    for cell in row.children
                ],
            }
            for row in rows
        ]
        return [{"type": "table", "content": content}]

    def inline(self, node: SyntaxTreeNode, marks: dict[str, Node] | None = None) -> list[Node]:
        nodes: list[Node] = []
        for child in node.children:
            self.spans(child, marks or {}, nodes)
        return _joined(nodes)

    def spans(self, node: SyntaxTreeNode, marks: dict[str, Node], into: list[Node]) -> None:
        match node.type:
            case "text":
                self.plain(node.content, marks, into)
            case "softbreak":
                into.append(_text(" ", marks))
            case "hardbreak":
                into.append({"type": "hardBreak"})
            case "code_inline":
                if node.content:
                    into.append(_text(node.content, {**marks, "code": {"type": "code"}}))
            case "link" | "image":
                # Loading an image from elsewhere tells its owner who reads the ticket.
                url = safe_link(node.attrs.get("href") or node.attrs.get("src"))
                if url:
                    marks = {**marks, "link": {"type": "link", "attrs": {"href": url}}}
                if node.type == "image":
                    alt = node.content.strip()
                    if alt or url:
                        into.append(_text(alt or url or "", marks))
                    return
                before = len(into)
                for child in node.children:
                    self.spans(child, marks, into)
                if len(into) == before and url:
                    into.append(_text(url, marks))
            case "inline" | "strong" | "em" | "s":
                if style := _STYLES.get(node.type):
                    marks = {**marks, style: {"type": style}}
                for child in node.children:
                    self.spans(child, marks, into)
            case _:
                if node.content:
                    into.append(_text(node.content, marks))

    def plain(self, text: str, marks: dict[str, Node], into: list[Node]) -> None:
        """Addresses become links, as they do when people type them in Jira."""
        end = 0
        if "link" not in marks:
            for match in _BARE_LINK.finditer(text):
                url = safe_link(_parser.normalizeLink(match[0]))
                if not url:
                    continue
                if match.start() > end:
                    into.append(_text(text[end : match.start()], marks))
                link = {"type": "link", "attrs": {"href": url}}
                into.append(_text(match[0], {**marks, "link": link}))
                end = match.end()
        if end < len(text):
            into.append(_text(text[end:], marks))


def _joined(nodes: list[Node]) -> list[Node]:
    """Join texts with the same marks, and leave out line breaks at the end."""
    result: list[Node] = []
    parts: list[str] = []

    def finish() -> None:
        if parts:
            result[-1]["text"] = "".join(parts)
            parts.clear()

    for node in nodes:
        if node["type"] == "text" and not node["text"]:
            continue
        if parts and node["type"] == "text" and node.get("marks") == result[-1].get("marks"):
            parts.append(node["text"])
            continue
        finish()
        result.append(node)
        if node["type"] == "text":
            parts.append(node["text"])
    finish()
    while result and result[-1]["type"] == "hardBreak":
        result.pop()
    return result
