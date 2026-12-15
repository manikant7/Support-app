"""Reading email as mail programs really write it."""

import base64
import quopri

import pytest

from supportapp.modules.email.compose import one_line
from supportapp.modules.email.parse import Received, parse
from supportapp.modules.email.quotes import strip_repetition
from supportapp.modules.email.text import html_to_markdown, markdown_to_html, plain_to_markdown

OWN = ["support@example.com"]


def make(head: str, body: bytes | str = b"Hello") -> bytes:
    if isinstance(body, str):
        body = body.encode()
    return head.strip().replace("\n", "\r\n").encode() + b"\r\n\r\n" + body.replace(b"\n", b"\r\n")


def read(head: str, body: bytes | str = b"Hello") -> Received:
    return parse(make(head, body), OWN)


BASIC = "From: Lena Fischer <Lena@Example.com>\nMessage-ID: <a@x>\nSubject: Hi"


def test_gmail_prefers_plain_text_and_keeps_the_history_apart() -> None:
    received = read(
        """
From: Lena Fischer <lena.fischer@gmail.com>
Message-ID: <CAF=abc+def@mail.gmail.com>
In-Reply-To: <second@example.com>
References: <first@example.com>
 <second@example.com>
Subject: =?UTF-8?Q?Re=3A_=5BSUP=2D12=5D_Gro=C3=9Fe_St=C3=B6rung?=
MIME-Version: 1.0
Content-Type: multipart/alternative; boundary="0000000000001"
""",
        """--0000000000001
Content-Type: text/plain; charset="UTF-8"
Content-Transfer-Encoding: quoted-printable

It works again, thanks!

On Mon, Dec 14, 2026 at 9:12=E2=80=AFAM Example support <support@example.com=
>
wrote:

> **Mina Park** wrote:
>
> Please try again.
>
--0000000000001
Content-Type: text/html; charset="UTF-8"

<div>It works again, thanks!</div>
--0000000000001--
""",
    )
    assert received.sender == "lena.fischer@gmail.com"
    assert received.sender_name == "Lena Fischer"
    assert received.subject == "Re: [SUP-12] Große Störung"
    assert received.message_id == "<CAF=abc+def@mail.gmail.com>"
    assert received.references == ["<second@example.com>", "<first@example.com>"]
    assert received.automatic is None
    assert "Please try again." in received.text
    assert strip_repetition(received.text) == "It works again, thanks!"


def test_outlook_html_with_signature_picture_and_screenshot() -> None:
    logo, screenshot = b"\x89PNG" + b"l" * 2000, b"\x89PNG" + b"s" * 20_000
    html = """<html><head><style>p {margin:0}</style></head><body><div>
<p class="MsoNormal">Guten Tag,<o:p></o:p></p>
<p class="MsoNormal">der Fehler ist <b>noch da</b>:<o:p></o:p></p>
<img src="cid:image002.png@01DB"><p>Gr&uuml;&szlig;e<br>Jürgen</p>
<img src="cid:image001.png@01DB">
<img src="https://tracker.example/pixel.gif">
<div style="border-top:solid #E1E1E1 1.0pt"><p><b>Von:</b> Support &lt;support@example.com&gt;
<br><b>Gesendet:</b> Montag, 14. Dezember 2026 09:12<br><b>An:</b> Jürgen Groß<br>
<b>Betreff:</b> [SUP-12] Fehler</p></div><p>Bitte noch einmal versuchen.</p></div></body></html>"""
    body = (
        b'--r\nContent-Type: text/html; charset="iso-8859-1"\n'
        b"Content-Transfer-Encoding: quoted-printable\n\n"
        + quopri.encodestring(html.encode("cp1252"))
        + b'\n--r\nContent-Type: image/png; name="image001.png"\nContent-ID: <image001.png@01DB>\n'
        b"Content-Transfer-Encoding: base64\n\n"
        + base64.encodebytes(logo)
        + b'\n--r\nContent-Type: image/png; name="image002.png"\nContent-ID: <image002.png@01DB>\n'
        b"Content-Transfer-Encoding: base64\n\n" + base64.encodebytes(screenshot) + b"\n--r--\n"
    )
    received = read(
        """
From: =?iso-8859-1?Q?Gro=DF=2C_J=FCrgen?= <juergen@firma.example>
Message-ID: <AM0PR01MB1234ABCDEF@AM0PR01MB1234.eurprd01.prod.exchangelabs.com>
Subject: =?iso-8859-1?Q?AW:_[SUP-12]_Fehler?=
MIME-Version: 1.0
X-Auto-Response-Suppress: DR, OOF, AutoReply
Content-Type: multipart/related; boundary="r"; type="text/html"
""",
        body,
    )
    assert received.sender_name == "Groß, Jürgen"
    assert received.automatic is None
    assert [(file.name, file.inline) for file in received.files] == [("image002.png", True)]
    assert "tracker" not in received.text
    assert "margin" not in received.text
    answer = strip_repetition(received.text)
    assert "der Fehler ist **noch da**:" in answer
    assert answer.endswith("Jürgen")


def test_apple_mail_flowed_text_around_a_file() -> None:
    received = read(
        """
From: Omar Haddad <omar@example.com>
Message-Id: <1B2C3D4E-5F60@example.com>
Subject: Invoice
Mime-Version: 1.0 (Mac OS X Mail 16.0)
Content-Type: multipart/mixed; boundary="Apple-Mail=_1"
""",
        b"--Apple-Mail=_1\nContent-Type: text/plain; charset=utf-8; format=flowed; delsp=yes\n\n"
        b"This is one long paragraph that the \nprogram broke, and here is the \nfile:\n\n"
        b"--Apple-Mail=_1\nContent-Disposition: inline; filename*=utf-8''M%C3%A4rz%202026.pdf\n"
        b"Content-Type: application/pdf\nContent-Transfer-Encoding: base64\n\nJVBERi0=\n"
        b"--Apple-Mail=_1\nContent-Type: text/plain; charset=utf-8\n\nSent from my iPhone\n"
        b"--Apple-Mail=_1--\n",
    )
    assert received.text.startswith(
        "This is one long paragraph that theprogram broke, and here is thefile:"
    )
    assert [(file.name, file.content) for file in received.files] == [("März 2026.pdf", b"%PDF-")]
    assert strip_repetition(received.text).endswith("file:")


@pytest.mark.parametrize(
    ("charset", "text"),
    [
        ("iso-2022-jp", "印刷できません。至急お願いします。"),
        ("shift_jis", "プリンターの件 ①"),
        ("euc-jp", "ログインできない"),
        ("gb2312", "打印机坏了"),
        ("big5", "印表機壞了"),
        ("ks_c_5601-1987", "프린터가 고장났어요"),
        ("windows-1252", "Grüße … „danke“"),
        ("iso-8859-1", "Grüße … „danke“"),
        ("koi8-r", "Принтер не работает"),
        ("utf-7", "Grüße"),
        ("unknown-8bit", "Grüße"),
        ("does-not-exist", "Grüße"),
        ("us-ascii", "Grüße, undeclared"),
    ],
)
def test_text_in_many_character_sets(charset: str, text: str) -> None:
    codec = {
        "iso-8859-1": "cp1252", "shift_jis": "cp932", "ks_c_5601-1987": "cp949",
        "unknown-8bit": "utf-8", "does-not-exist": "utf-8", "us-ascii": "utf-8",
    }.get(charset, charset)  # fmt: skip
    head = f"{BASIC}\nContent-Type: text/plain; charset={charset}\nContent-Transfer-Encoding: 8bit"
    assert read(head, text.encode(codec)).text == text


def test_japanese_characters_that_the_declared_set_does_not_have() -> None:
    # A 1 in a circle, as many programs send it.
    body = b"\x1b$B-!8\x3d>]\x1b(B"
    head = f"{BASIC}\nContent-Type: text/plain; charset=ISO-2022-JP"
    assert read(head, body).text == "①現象"


def test_headers_that_break_the_rules() -> None:
    raw = (
        b"From: J\xfcrgen Gro\xdf <juergen@example.com>\r\n"
        b"Subject: St\xf6rung =?utf-8?B?w7w?= =?nonsense?Q?x?=\r\n"
        b"Message-ID: no brackets here\r\nReferences: <ok@x> <bro ken> garbage <ok2@x>\r\n"
        b"Content-Type: text/plain; charset\r\n\r\nHi\x00 there\r\n"
    )
    received = parse(raw, OWN)
    assert received.sender == "juergen@example.com"
    assert received.sender_name == "Jürgen Groß"
    assert received.subject.startswith("Störung")
    assert received.message_id.startswith("sha256:")
    assert received.references == ["<ok2@x>", "<ok@x>"]
    assert received.text == "Hi there"


@pytest.mark.parametrize(
    ("header", "sender"),
    [
        ("Lena Fischer <lena@example.com>", "lena@example.com"),
        ("lena@example.com", "lena@example.com"),
        ('"Fischer, Lena" <LENA@example.com>', "lena@example.com"),
        ('"admin@example.com" <evil@example.org>', "evil@example.org"),
        ("admin@example.com <evil@example.org>", "evil@example.org"),
        ("<>", None),
        ("Undisclosed", None),
        ("", None),
        ("email@system.invalid", None),
    ],
)
def test_sender(header: str, sender: str | None) -> None:
    received = read(f"From: {header}\nSubject: x\nMessage-ID: <a@x>")
    assert received.sender == sender
    assert (received.automatic is None) == (sender is not None)


@pytest.mark.parametrize(
    ("header", "ignored"),
    [
        ("Auto-Submitted: auto-replied", True),
        ("Auto-Submitted: Auto-Generated; owner=x", True),
        ("Auto-Submitted: no", False),
        ("Precedence: bulk", True),
        ("Precedence: list", True),
        ("List-Id: Friends <friends.example.org>", True),
        ("List-Id: Support <support.example.com>\nPrecedence: list", False),
        ("X-Autoreply: yes", True),
        ("Return-Path: <>", True),
        ("Return-Path: <lena@example.com>", False),
        ("X-Auto-Response-Suppress: All", False),
    ],
)
def test_automatic_messages_are_recognised(header: str, ignored: bool) -> None:
    assert (read(f"{BASIC}\n{header}").automatic is not None) == ignored


def test_our_own_messages_are_recognised() -> None:
    assert read("From: Support <support@example.com>\nMessage-ID: <a@x>").automatic


BOUNCE = """--b
Content-Type: text/plain

Delivery failed.
--b
Content-Type: message/delivery-status

Reporting-MTA: dns; mx.example.com

Final-Recipient: rfc822; lena@example.com
Action: {action}
Status: 5.1.1
--b
Content-Type: {kind}

From: support@example.com
Message-ID: <ours@example.com>
Subject: Hi

--b--
"""


@pytest.mark.parametrize("kind", ["message/rfc822", "text/rfc822-headers"])
def test_bounces_name_what_was_not_delivered(kind: str) -> None:
    head = (
        "From: MAILER-DAEMON@mx.example.com\nReturn-Path: <>\nMessage-ID: <bounce@mx>\n"
        'Content-Type: multipart/report; report-type=delivery-status; boundary="b"'
    )
    received = read(head, BOUNCE.format(action="failed", kind=kind))
    assert received.automatic
    assert received.bounced == ["<ours@example.com>"]
    assert read(head, BOUNCE.format(action="delayed", kind=kind)).bounced == []


def test_files_of_every_kind() -> None:
    received = read(
        f'{BASIC}\nContent-Type: multipart/mixed; boundary="m"',
        b"--m\nContent-Type: text/plain\n\nSee below\n"
        b'--m\nContent-Type: text/plain; name="log.txt"\nContent-Disposition: attachment\n\nline\n'
        b"--m\nContent-Type: message/rfc822\n\nFrom: a@b\nSubject: Inner thing\n\nInner text\n"
        b"--m\nContent-Type: text/calendar; method=REQUEST\n\nBEGIN:VCALENDAR\n"
        b"--m\nContent-Type: application/pkcs7-signature; name=smime.p7s\n\nxx\n"
        b'--m\nContent-Type: application/octet-stream; name="=?utf-8?Q?B=C3=BCcher.zip?="\n'
        b"Content-Transfer-Encoding: base64\n\nAAEC\n--m--\n",
    )
    assert received.text == "See below"
    assert [file.name for file in received.files] == [
        "log.txt", "Inner thing.eml", "invitation.ics", "Bücher.zip",
    ]  # fmt: skip
    assert b"Inner text" in received.files[1].content
    assert received.files[3].content == b"\x00\x01\x02"


def test_hostile_structures_do_no_harm() -> None:
    depth = 60
    body = "".join(
        f'--b{i}\nContent-Type: multipart/mixed; boundary="b{i + 1}"\n\n' for i in range(depth)
    )
    nested = read(f'{BASIC}\nContent-Type: multipart/mixed; boundary="b0"', body + "deep")
    assert nested.text == ""
    assert parse(b"", OWN).automatic
    assert parse(b"\xff\x00\xfe" * 100, OWN).automatic
    html = "<div>" * 3000 + "deep text" + "</div>" * 3000
    assert "deep text" in read(f"{BASIC}\nContent-Type: text/html", html).text
    # Cut in the middle, as with an email that is too large.
    cut = read(
        f'{BASIC}\nContent-Type: multipart/mixed; boundary="m"',
        b"--m\nContent-Type: text/plain\n\nThe text\n"
        b"--m\nContent-Type: image/png\nContent-Transfer-Encoding: base64\n\nAAAA",
    )
    assert cut.text == "The text"


@pytest.mark.parametrize(
    ("plain", "html"),
    [
        ("first\nsecond", "<p>first<br />\nsecond</p>"),
        ("C:\\new\\*.log", "<p>C:\\new\\*.log</p>"),
        ("*not* __bold__ `code` a_b_c", "<p>*not* __bold__ `code` a_b_c</p>"),
        ("2 * 3 * 4", "<p>2 * 3 * 4</p>"),
        ("# no title", "<p># no title</p>"),
        ("text\n---", "<p>text<br />\n---</p>"),
        ("<script>alert(1)</script>", "<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>"),
        ("[a](javascript:alert(1))", "<p>[a](javascript:alert(1))</p>"),
        ("- one\n- two", "<ul>\n<li>one</li>\n<li>two</li>\n</ul>"),
        ("        indented", "<p>indented</p>"),
        ("https://x.example/a_b_c*~d", "<p>https://x.example/a_b_c*~d</p>"),
    ],
)
def test_plain_text_looks_the_same_as_markdown(plain: str, html: str) -> None:
    assert html in markdown_to_html(plain_to_markdown(plain)).replace("</p>\n<", "</p><")


def test_html_becomes_harmless_markdown() -> None:
    text = html_to_markdown(
        "<title>x</title><h1>Hi</h1><p>a&nbsp;<a href='https://x.example'>link</a></p>"
        "<script>alert(1)</script><ul><li>one</li></ul><img src='//evil.example/p.png' alt='z'>"
    )
    assert text == "# Hi\n\na [link](https://x.example)\n\n- one"


def test_sent_html_has_no_images_and_no_code() -> None:
    html = markdown_to_html(
        "![pixel](https://evil.example/p.png) <img src=x> [a](javascript:alert(1)) **b**"
    )
    assert "<img" not in html
    assert 'href="javascript' not in html
    assert "<strong>b</strong>" in html


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        (
            "Danke!\n\nAm Mo., 14. Dez. 2026 um 09:12 schrieb Support <s@example.com>:\n\n> Hallo",
            "Danke!",
        ),
        ("Ok\n\nLe lun. 14 déc. 2026 à 09:12, Support <s@x.de> a écrit :\n> Bonjour\n", "Ok"),
        ("了解\n\n2026年12月14日(月) 9:12 Support <s@example.com>:\n> こんにちは", "了解"),
        ("Yes\n-- \nLena Fischer\nNorthwind\n\n> Is it ok?", "Yes"),
        ("Yes\n\n> Is it ok?\n-- \nLena", "Yes"),
        (
            "Done.\n\n________________________________\nFrom: Support <s@example.com>\n"
            "Sent: Monday, 14 December 2026 09:12\nTo: Lena\nSubject: Hi\n\nOld text",
            "Done.",
        ),
        ("Done.\n\n-----Ursprüngliche Nachricht-----\nVon: Support\n\nAlt", "Done."),
        ("Done.\n\nVon meinem iPhone gesendet", "Done."),
        # In doubt, everything stays.
        ("> Is it on?\nYes\n> Since when?\nMonday", None),
        ("See what I wrote:\n\n> my own quote", "See what I wrote:"),
        ("Thanks!\n\nOn Monday, Help desk wrote:\n> my own quote", "Thanks!"),
        ("Danke!\n\nAm Montag schrieb Support:\n> Zitat", "Danke!"),
        ("On Monday I wrote to the bank:\n\n> no, below", None),
        ("From: the menu, choose Print.\nIt fails.", None),
        ("Server A\n--\nServer B is down", None),
        ("> only a quote", None),
        ("Please call:\n" + "-- \n" + "line\n" * 30, None),
    ],
)
def test_repetition_is_removed_from_answers(text: str, kept: str | None) -> None:
    markdown = plain_to_markdown(text).strip()
    assert strip_repetition(markdown) == (markdown if kept is None else kept)


def test_headers_cannot_be_injected() -> None:
    assert one_line("a\r\nBcc: x@y\u2028z\x00", 100) == "a Bcc: x@y z"
