import random
import re
import time
from typing import Any

import pytest

from supportapp_jira.testing import document_problem
from supportapp_jira.to_adf import to_adf
from supportapp_jira.to_markdown import to_markdown

type Node = dict[str, Any]


def text(value: str, *marks: str, link: str = "") -> Node:
    found: list[Node] = [{"type": mark} for mark in marks]
    if link:
        found.append({"type": "link", "attrs": {"href": link}})
    return {"type": "text", "text": value, **({"marks": found} if found else {})}


def block(kind: str, *content: Node, **attrs: Any) -> Node:
    node: Node = {"type": kind}
    if attrs:
        node["attrs"] = attrs
    if content:
        node["content"] = list(content)
    return node


def paragraph(*content: Node | str) -> Node:
    return block("paragraph", *(text(c) if isinstance(c, str) else c for c in content))


def document(*content: Node) -> Node:
    return {"type": "doc", "version": 1, "content": list(content)}


def item(*content: Node) -> Node:
    return block("listItem", *content)


SAME_BOTH_WAYS: list[tuple[str, list[Node]]] = [
    ("Hello", [paragraph("Hello")]),
    ("One\n\nTwo", [paragraph("One"), paragraph("Two")]),
    ("One\\\nTwo", [paragraph("One", block("hardBreak"), "Two")]),
    ("### Title", [block("heading", text("Title"), level=3)]),
    (
        "**bold** _italic_ ~~gone~~ `code`",
        [
            paragraph(
                text("bold", "strong"),
                " ",
                text("italic", "em"),
                " ",
                text("gone", "strike"),
                " ",
                text("code", "code"),
            )
        ],
    ),
    (
        "**bold _and italic_**",
        [paragraph(text("bold ", "strong"), text("and italic", "strong", "em"))],
    ),
    ("in*tern*al", [paragraph("in", text("tern", "em"), "al")]),
    (
        "[a page](https://example.com/a?b=1&c=2)",
        [paragraph(text("a page", link="https://example.com/a?b=1&c=2"))],
    ),
    (
        "See https://example.com/a for more",
        [
            paragraph(
                "See ", text("https://example.com/a", link="https://example.com/a"), " for more"
            )
        ],
    ),
    (
        "<https://example.com/a_b>.",
        [paragraph(text("https://example.com/a_b", link="https://example.com/a_b"), ".")],
    ),
    (
        "[`code`](mailto:ann@example.com)",
        [paragraph(text("code", "code", link="mailto:ann@example.com"))],
    ),
    (
        "- one\n- two\n  - deeper\n    1. deepest",
        [
            block(
                "bulletList",
                item(paragraph("one")),
                item(
                    paragraph("two"),
                    block(
                        "bulletList",
                        item(
                            paragraph("deeper"),
                            block("orderedList", item(paragraph("deepest")), order=1),
                        ),
                    ),
                ),
            )
        ],
    ),
    (
        "9. nine\n10. ten\n    - with more",
        [
            block(
                "orderedList",
                item(paragraph("nine")),
                item(paragraph("ten"), block("bulletList", item(paragraph("with more")))),
                order=9,
            )
        ],
    ),
    (
        "- one\n\n  more of it\n\n  ```\n  code\n\n  more\n  ```\n\n- two",
        [
            block(
                "bulletList",
                item(
                    paragraph("one"),
                    paragraph("more of it"),
                    block("codeBlock", text("code\n\nmore")),
                ),
                item(paragraph("two")),
            )
        ],
    ),
    (
        "- one\n\n* another list",
        [
            block("bulletList", item(paragraph("one"))),
            block("bulletList", item(paragraph("another list"))),
        ],
    ),
    (
        "```python\nif a:\n    b(`c`)\n```",
        [block("codeBlock", text("if a:\n    b(`c`)"), language="python")],
    ),
    ("````\n```\n````", [block("codeBlock", text("```"))]),
    ("```\n```", [block("codeBlock")]),
    (
        "> quoted\n>\n> - list",
        [block("blockquote", paragraph("quoted"), block("bulletList", item(paragraph("list"))))],
    ),
    ("above\n\n---\n\nbelow", [paragraph("above"), block("rule"), paragraph("below")]),
    (
        "| A | B |\n| --- | --- |\n| `x\\|y` | **z** |\n|  | a\\|b |",
        [
            block(
                "table",
                block(
                    "tableRow",
                    block("tableHeader", paragraph("A")),
                    block("tableHeader", paragraph("B")),
                ),
                block(
                    "tableRow",
                    block("tableCell", paragraph(text("x|y", "code"))),
                    block("tableCell", paragraph(text("z", "strong"))),
                ),
                block(
                    "tableRow",
                    block("tableCell", {"type": "paragraph"}),
                    block("tableCell", paragraph("a|b")),
                ),
            )
        ],
    ),
    (
        "- [ ] to do\n- [x] **done**\n  - [ ] below",
        [
            block(
                "taskList",
                block("taskItem", text("to do"), localId="", state="TODO"),
                block("taskItem", text("done", "strong"), localId="", state="DONE"),
                block(
                    "taskList",
                    block("taskItem", text("below"), localId="", state="TODO"),
                    localId="",
                ),
                localId="",
            )
        ],
    ),
    # What looks like Markdown but is not
    (r"2 \* 3 \* 4, snake_case, \_x\_", [paragraph("2 * 3 * 4, snake_case, _x_")]),
    (r"C:\Users\ann\\\_old", [paragraph(r"C:\Users\ann\_old")]),
    (r"\# no title", [paragraph("# no title")]),
    (r"1\. no list", [paragraph("1. no list")]),
    (r"\- no list", [paragraph("- no list")]),
    (r"\> no quote", [paragraph("> no quote")]),
    ("first\\\n\\---", [paragraph("first", block("hardBreak"), "---")]),
    ("a | b\\\n\\-|-", [paragraph("a | b", block("hardBreak"), "-|-")]),
    (r"\<b>not HTML\</b> \&amp;", [paragraph("<b>not HTML</b> &amp;")]),
    (r"[no\](https://link.example)", [paragraph("[no](", "https://link.example", ")")]),
    ("[ERROR] disk", [paragraph("[ERROR] disk")]),
    (r"[ERROR\]: disk", [paragraph("[ERROR]: disk")]),
    ("[ ] no task", [paragraph("[ ] no task")]),
    ("- \\[ ] no task", [block("bulletList", item(paragraph("[ ] no task")))]),
    (
        "+ - -\n\n    ```\n    x\n    ```",
        [
            block(
                "bulletList",
                item(
                    block(
                        "bulletList",
                        item(
                            block("bulletList", item({"type": "paragraph"})),
                            block("codeBlock", text("x")),
                        ),
                    )
                ),
            )
        ],
    ),
    ("# C \\#", [block("heading", text("C #"), level=1)]),
]


def simplified(node: Any) -> Any:
    """Without IDs, whose values do not matter, and with texts of the same kind joined."""
    if isinstance(node, list):
        result: list[Any] = []
        for child in map(simplified, node):
            last = result[-1] if result else {}
            if child.get("type") == last.get("type") == "text" and child.get("marks") == last.get(
                "marks"
            ):
                last["text"] += child["text"]
            else:
                result.append(child)
        return result
    node = dict(node)
    if "attrs" in node:
        node["attrs"] = {k: v for k, v in node["attrs"].items() if k != "localId"}
    if "marks" in node:
        node["marks"] = sorted(node["marks"], key=lambda mark: str(mark["type"]))
        if node["text"].startswith("https://link.example"):
            del node["marks"]
    if node.get("content"):
        node["content"] = simplified(node["content"])
    else:
        node.pop("content", None)
    return node


@pytest.mark.parametrize(("markdown", "nodes"), SAME_BOTH_WAYS, ids=lambda value: str(value)[:30])
def test_both_ways(markdown: str, nodes: list[Node]) -> None:
    assert to_markdown(document(*nodes)) == markdown
    adf = to_adf(markdown)
    assert document_problem(adf) is None
    assert simplified(adf) == simplified(document(*nodes))


@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        ("one\ntwo", "one two"),
        ("*a* __b__", "_a_ **b**"),
        ("* a\n* b", "- a\n- b"),
        ("Title\n=====", "# Title"),
        ("    code", "```\ncode\n```"),
        ("![logo](https://example.com/a.png)", "[logo](https://example.com/a.png)"),
        ("![](https://example.com/a.png)", "https://example.com/a.png"),
        ("[](https://example.com)", "https://example.com"),
        ("**bold `code`**", "**bold** `code`"),
        # What ADF does not allow there
        ("> # Title\n>\n> > deeper\n>\n> ---", "> **Title**\n>\n> deeper"),
        ("- # Title\n- > quote", "- **Title**\n- quote"),
        ("> | a | b |\n> |---|---|\n> | c | d |", "> a | b\n>\n> c | d"),
        ("> - [x] task", "> - \\[x] task"),
        ("- [x] task\n- no task", "- \\[x] task\n- no task"),
        # Definitions would disappear.
        ("[ERROR]: disk full", r"[ERROR\]: disk full"),
        ("", ""),
        (" \n\n ", ""),
        ("-", "-"),
        ("> ", ""),
        ("a\x00b\x08c\x1bd\ud800", "abcd"),
    ],
)
def test_markdown_that_comes_back_differently(markdown: str, expected: str) -> None:
    adf = to_adf(markdown)
    assert document_problem(adf) is None
    assert to_markdown(adf) == expected
    assert to_markdown(to_adf(expected)) == expected


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "JAVASCRIPT:alert(1)",
        "data:text/html,x",
        "file:///etc/passwd",
        "//example.com",
        "/browse/ABC-1",
        "https://",
        "https://[",
        "java\nscript:x",
        "https://a.example/\\b c",
    ],
)
def test_only_web_pages_and_email_become_links(url: str) -> None:
    assert to_markdown(document(paragraph(text("here", link=url)))) == "here"
    for markdown in (f"[here]({url})", f"[here](<{url}>)", f"<{url}>", f"![here]({url})"):
        adf = to_adf(markdown)
        assert document_problem(adf) is None
        for node in _all_nodes(adf):
            for mark in node.get("marks", []):
                # "https://a.example/" in the last one is an address of its own.
                assert mark["type"] != "link" or mark["attrs"]["href"].startswith("https://a.")


def _all_nodes(node: Node) -> list[Node]:
    return [node, *(found for child in node.get("content", []) for found in _all_nodes(child))]


def test_an_address_cannot_end_the_link() -> None:
    url = "https://example.com/a_(b)?c=[d]&copy;"
    markdown = to_markdown(document(paragraph(text("x", link=url), text("y"))))
    assert markdown == "[x](https://example.com/a_%28b%29?c=%5Bd%5D&amp;copy;)y"
    [link, _] = to_adf(markdown)["content"][0]["content"]
    assert link["marks"][0]["attrs"]["href"] == "https://example.com/a_%28b%29?c=%5Bd%5D&copy;"


@pytest.mark.parametrize(
    ("node", "expected"),
    [
        (paragraph(block("mention", id="1", text="@Ann"), " hi"), "@Ann hi"),
        (paragraph(block("mention", id="1")), "@someone"),
        (paragraph(block("emoji", shortName=":smile:", text="😄")), "😄"),
        (paragraph(block("emoji", shortName=":custom_one:")), ":custom_one:"),
        (paragraph(block("date", timestamp="1761955200000")), "2025-11-01"),
        (paragraph(block("date", timestamp="x" * 5)), "xxxxx"),
        (paragraph(block("status", text="IN *PROGRESS*", color="blue")), r"IN \*PROGRESS\*"),
        (paragraph(block("inlineCard", url="https://example.com/a")), "https://example.com/a"),
        (block("blockCard", url="https://example.com/a"), "https://example.com/a"),
        (block("embedCard", url="javascript:x", layout="wide"), "javascript:x"),
        (
            block(
                "mediaSingle",
                block("media", id="1", type="file", collection="", alt="screen.png"),
                block("caption", text("Before")),
                layout="center",
            ),
            "[file: screen.png]\n\nBefore",
        ),
        (
            block(
                "mediaGroup",
                block("media", id="1", type="file", collection=""),
                block("media", id="2", type="file", collection="", alt="b"),
            ),
            "[file]\n\n[file: b]",
        ),
        (
            block(
                "panel",
                paragraph("Careful"),
                block("heading", text("H"), level=2),
                panelType="note",
            ),
            "> Careful\n>\n> ## H",
        ),
        (block("expand", paragraph("inside"), title="More"), "**More**\n\ninside"),
        (
            block(
                "decisionList", block("decisionItem", text("We do"), localId="1", state="DECIDED")
            ),
            "- We do",
        ),
        (
            block(
                "taskList",
                block("blockTaskItem", paragraph("a"), paragraph("b"), localId="", state="DONE"),
                localId="",
            ),
            "- [x] a b",
        ),
        (
            block(
                "layoutSection",
                block("layoutColumn", paragraph("left"), width=50),
                block("layoutColumn", paragraph("right"), width=50),
            ),
            "left\n\nright",
        ),
        (block("somethingNew", block("inside", text("kept"))), "kept"),
        (block("somethingNew", text="kept"), "kept"),
        (paragraph("a", block("newInline", text="kept")), "akept"),
        (paragraph(text("u", "underline"), text("c", "annotation")), "uc"),
        (
            block(
                "table",
                block(
                    "tableRow",
                    block("tableCell", paragraph("a"), paragraph("b"), colspan=2),
                    block(
                        "tableCell", block("bulletList", item(paragraph("c")), item(paragraph("d")))
                    ),
                ),
                block("tableRow", block("tableCell", block("codeBlock", text("e\nf")))),
            ),
            "| a b |  | c d |\n| --- | --- | --- |\n| `e f` |",
        ),
        # Spaces cannot be inside the marks.
        (paragraph("a", text(" b ", "strong"), "c"), "a **b** c"),
        (paragraph("a", text(" ", "strong"), "c"), "a c"),
        # Markdown cannot express these, so only the style is lost.
        (paragraph(text("a:", "strong"), "b"), "a:b"),
        (paragraph(text("ab", "strong"), text("cd", "em"), "ef"), "**ab**cdef"),
        (paragraph("", block("hardBreak"), " a ", block("hardBreak")), "a"),
        (block("heading", text("a"), block("hardBreak"), text("b"), level=99), "# a b"),
    ],
    ids=lambda value: str(value)[:40],
)
def test_what_only_jira_has(node: Node, expected: str) -> None:
    markdown = to_markdown(document(node))
    assert markdown == expected
    assert document_problem(to_adf(markdown)) is None


def test_an_exclamation_mark_before_a_link_makes_no_image() -> None:
    adf = document(paragraph("Look!", text("here", link="https://example.com")))
    assert simplified(to_adf(to_markdown(adf))) == adf


@pytest.mark.parametrize("value", [None, 5, [], {}, {"content": None}, {"content": ["x", 1]}])
def test_nonsense_is_empty(value: object) -> None:
    assert to_markdown(value) == ""


PIECES = [
    *("a", "b c", "é", "字。", "€", "👍", "\u00a0", " ", "\t", "  \n", "\n", "\n\n", "\n    "),
    *("**", "*", "__", "_", "~~", "~", "`", "``", "\\", "<", ">", "&", "&amp;", "|", "#", "=", "!"),
    *("[", "]", "](", ")", "(", "](https://x.example/a_b)", "![", ":", ";", ".", "1.", "---"),
    *("\n- ", "\n  - ", "\n* ", "\n1. ", "\n2) ", "\n> ", "\n# ", "\n```py\n", "\n```\n", "[ ] "),
    *("\n- [x] ", "\n| a | b |\n| - | - |\n| ", "https://x.example/a", "<https://x.example/b_c>"),
]


def words(value: str) -> str:
    """What must never be lost, in the same order."""
    return re.sub(r"[^a-z字é👍]", "", value)


def test_random_markdown_is_valid_and_stable_after_one_round_trip() -> None:
    for seed in range(2000):
        chance = random.Random(seed)  # noqa: S311
        markdown = "".join(chance.choices(PIECES, k=chance.randint(1, 15)))
        adf = to_adf(markdown)
        assert document_problem(adf) is None, (seed, markdown)
        once = to_markdown(adf)
        again = to_adf(once)
        assert document_problem(again) is None, (seed, markdown)
        assert to_markdown(again) == once, (seed, markdown)


def _random_inline(chance: random.Random) -> list[Node]:
    nodes = []
    for _ in range(chance.randint(0, 5)):
        if chance.random() < 0.1:
            nodes.append(block("hardBreak"))
            continue
        pieces = [piece for piece in PIECES if "\n" not in piece and "amp" not in piece]
        value = "".join(chance.choices(pieces, k=chance.randint(1, 5)))
        if chance.random() < 0.2:
            nodes.append(text(value, "code"))
            continue
        marks = [mark for mark in ("strong", "em", "strike") if chance.random() < 0.25]
        link = "https://l.example/" if chance.random() < 0.15 else ""
        nodes.append(text(value, *marks, link=link))
    return nodes


def _random_block(chance: random.Random, depth: int = 0) -> Node:
    kind = chance.choice(
        ["paragraph", "paragraph", "codeBlock"]
        + (["heading", "rule", "table", "blockquote"] if depth == 0 else [])
        + (["bulletList", "orderedList"] if depth < 3 else [])
    )
    match kind:
        case "codeBlock":
            return block(
                kind, text("".join(chance.choices(["a", "`", "\n", " ", "~~~"], k=5)) + "b")
            )
        case "heading":
            return block(kind, *_random_inline(chance), level=2)
        case "rule":
            return block(kind)
        case "table":
            rows = [
                block(
                    "tableRow",
                    *(
                        block("tableCell", block("paragraph", *_random_inline(chance)))
                        for _ in range(2)
                    ),
                )
                for _ in range(2)
            ]
            return block(kind, *rows)
        case "bulletList" | "orderedList":
            items = [
                item(*(_random_block(chance, depth + 1) for _ in range(chance.randint(1, 3))))
                for _ in range(chance.randint(1, 3))
            ]
            return block(kind, *items)
        case "blockquote":
            return block(kind, *(_random_block(chance, 1) for _ in range(chance.randint(1, 3))))
        case _:
            return block(kind, *_random_inline(chance))


def _all_text(node: Node) -> str:
    return "".join(str(found.get("text", "")) for found in _all_nodes(node))


def test_random_documents_from_jira_keep_their_text() -> None:
    for seed in range(1500):
        chance = random.Random(seed)  # noqa: S311
        adf = document(*(_random_block(chance) for _ in range(chance.randint(1, 4))))
        back = to_adf(to_markdown(adf))
        assert document_problem(back) is None, seed
        assert re.sub(r"\s", "", _all_text(back)) == re.sub(r"\s", "", _all_text(adf)), seed
        assert to_markdown(to_adf(to_markdown(back))) == to_markdown(back), seed


SIZE = 50_000
HOSTILE = {
    "quotes": ">" * SIZE,
    "lists": "- " * (SIZE // 2) + "x",
    "numbers": "1) " * (SIZE // 3) + "x",
    "brackets": "[" * SIZE,
    "images": "![" * (SIZE // 2),
    "links": "[a](" * (SIZE // 4),
    "brackets both ways": "[a][" * (SIZE // 4),
    "stars": "*" * SIZE,
    "open emphasis": "*a " * (SIZE // 3),
    "mixed emphasis": "**a *b _c " * (SIZE // 10),
    "backticks": " ".join("`" * i for i in range(1, 310)),
    "less than": "<" * SIZE,
    "ampersands": "&" * SIZE,
    "backslashes": "\\" * SIZE,
    "pipes": "|" * (SIZE // 2) + "\n" + "|-" * (SIZE // 4),
    "wide table": "|" + "a|" * 300 + "\n|" + "-|" * 300 + "\n" + "|a\n" * 3000,
    "steps": "\n".join("  " * i + "- x" for i in range(220)),
    "addresses": "http://a.b " * (SIZE // 11),
    "one address": "http://a" + "." * SIZE,
    "spaces": "a" + " " * SIZE + "b",
    "underscores": "a_" * (SIZE // 2),
    "lines": "a\n" * (SIZE // 2),
}


@pytest.mark.parametrize("name", HOSTILE)
def test_hostile_markdown_takes_little_time_and_keeps_its_text(name: str) -> None:
    markdown = HOSTILE[name]
    start = time.perf_counter()
    adf = to_adf(markdown)
    once = to_markdown(adf)
    assert time.perf_counter() - start < 30  # Most take less than a second.
    if name != "wide table":
        assert document_problem(adf) is None
    assert words(_all_text(adf)) == words(re.sub(r"https?", "", markdown)) or "addr" in name
    assert to_markdown(to_adf(once)) == once


def test_deep_documents_from_jira_do_not_overflow() -> None:
    node = paragraph("the end")
    for _ in range(5000):
        node = block("bulletList", item(paragraph("x"), node))
    start = time.perf_counter()
    markdown = to_markdown(document(node))
    assert time.perf_counter() - start < 30
    assert markdown.endswith("the end")
    assert markdown.count("x") == 5000


def test_many_numbered_items_take_little_time() -> None:
    start = time.perf_counter()
    items = [item(paragraph("x")) for _ in range(20_000)]
    markdown = to_markdown(document(block("orderedList", *items)))
    assert markdown.endswith("\n20000. x")
    assert time.perf_counter() - start < 30
