"""Removes what an answer repeats from before. Only from answers, because the ticket then has it
already. Whatever is not clearly a repetition stays."""

import re

from supportapp.modules.email.text import SIGNATURE

# "From: ..." in the languages that mail programs are commonly set to.
_FROM = r"From|Von|De|Da|Van|Od|Från|Fra|Lähettäjä|От|Kimden|差出人|发件人|寄件者|보낸 사람"
_FIELD = re.compile(
    r"^\s*\**\s*(?P<name>[^\W\d][^:\uff1a*]{0,24}?)\s*\**\s*[:\uff1a]\s*\**\s*\S", re.UNICODE
)
_FROM_LINE = re.compile(
    rf"^\s*\**\s*(?:{_FROM})\s*\**\s*[:\uff1a]\s*\**.*(?:@|<|\w)", re.IGNORECASE
)
_DIVIDER = re.compile(r"^\s*\\?(?:-{3,}|_{3,}|(?:\*\s?){3,})\s*$")
_ORIGINAL = re.compile(
    r"^\s*\\?-{2,}\s*(?:Original Message|Ursprüngliche Nachricht|Original-?Nachricht|"
    r"Message d['\u2019]origine|Mensaje original|Messaggio originale|Oorspronkelijk bericht|"
    r"Mensagem original|元のメッセージ)\s*-{2,}\s*$",
    re.IGNORECASE,
)
_MOBILE = re.compile(
    r"^\s*(?:Sent from my [\w ]{2,40}|Sent from Outlook for \w+|Get Outlook for \w+.*|"
    r"Von meinem [\w ]{2,40} gesendet|Gesendet von (?:meinem|Outlook für) [\w ]{2,40}|"
    r"Envoyé de mon [\w ]{2,40}|Enviado desde mi [\w ]{2,40}|iPhoneから送信)\.?\s*$",
    re.IGNORECASE,
)
# Some programs leave the date out, or write only the day.
_WROTE = re.compile(
    r"^\s*(?:On|Am|Le|El|Il|Op|Den|Em)\b.{1,200}\b"
    r"(?:wrote|schrieb|a écrit|escribió|ha scritto|schreef|skrev|escreveu)\b.{0,100}[:\uff1a]\s*$"
)
_DATE = re.compile(r"\d{1,4}[./年-]\s?\d{1,2}|\b(?:19|20)\d{2}\b|\d{1,2}:\d{2}")
MAX_SIGNATURE_LINES = 12


def _is_quote(line: str) -> bool:
    return line.lstrip().startswith(">")


def _start_of_introduction(lines: list[str], end: int) -> int:
    """Where "On Monday, Mina wrote:" starts, if it ends before `end`. It can have several lines."""
    last = end
    while last > 0 and not lines[last - 1].strip():
        last -= 1
    if last == 0 or not lines[last - 1].rstrip().endswith((":", "\uff1a")):
        return end
    for start in range(last - 1, max(last - 5, -1), -1):
        if not lines[start].strip() or _is_quote(lines[start]):
            break
        joined = " ".join(lines[start:last])
        starts = start == 0 or not lines[start - 1].strip()
        if _DATE.search(joined) and (starts or re.match(r"\s*(On|Am|Le|El|Il|Op|Den)\b", joined)):
            return start
        if starts and ("@" in joined or _WROTE.match(joined)):
            return start
    return end


def _cut_quote_at_end(lines: list[str]) -> list[str]:
    """A quote with an answer below or in between is left alone."""
    start = len(lines)
    while start > 0 and (_is_quote(lines[start - 1]) or not lines[start - 1].strip()):
        start -= 1
    if not any(_is_quote(line) for line in lines[start:]):
        return lines
    return lines[: _start_of_introduction(lines, start)]


def _cut_original(lines: list[str]) -> list[str]:
    """What Outlook puts below an answer: perhaps a line, then From, Sent, To and Subject."""
    for index, line in enumerate(lines):
        if _ORIGINAL.match(line):
            return lines[:index]
        if not _FROM_LINE.match(line):
            continue
        following = [text for text in lines[index + 1 : index + 9] if text.strip()][:4]
        fields = 0
        for text in following:
            if not _FIELD.match(text):
                break
            fields += 1
        if fields < 2:
            continue
        while index > 0 and (not lines[index - 1].strip() or _DIVIDER.match(lines[index - 1])):
            index -= 1
        return lines[:index]
    return lines


def _cut_signature(lines: list[str]) -> list[str]:
    for index in range(len(lines) - 1, -1, -1):
        if lines[index].strip() == SIGNATURE:
            return lines[:index] if len(lines) - index <= MAX_SIGNATURE_LINES else lines
    last = len(lines)
    while last > 0 and not lines[last - 1].strip():
        last -= 1
    return lines[: last - 1] if last and _MOBILE.match(lines[last - 1]) else lines


def strip_repetition(text: str) -> str:
    """`text` is Markdown made from an email. Returns all of it if nothing else would be left."""
    lines = text.split("\n")
    # Signatures stand above or below the quote.
    for cut in (_cut_original, _cut_signature, _cut_quote_at_end, _cut_signature):
        lines = cut(lines)
    return "\n".join(lines).strip() or text
