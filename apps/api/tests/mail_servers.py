"""Mail servers inside the test process. They speak just enough of SMTP and IMAP."""

import asyncio
import base64
import re
import ssl
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email import message_from_bytes, policy
from email.message import EmailMessage

PASSWORD = "mail-password"  # noqa: S105


class _Server:
    tls: ssl.SSLContext | None = None
    port: int = 0
    connections: int = 0

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        raise NotImplementedError

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        try:
            await self.handle(reader, writer)
        except ConnectionError, asyncio.IncompleteReadError, ssl.SSLError:
            pass
        finally:
            writer.close()

    @asynccontextmanager
    async def running(self, *, implicit_tls: bool = False) -> AsyncGenerator[int]:
        server = await asyncio.start_server(
            self._serve, "127.0.0.1", 0, ssl=self.tls if implicit_tls else None
        )
        self.port = server.sockets[0].getsockname()[1]
        try:
            yield self.port
        finally:
            server.close()


def _plain(user_and_password: bytes) -> str:
    return user_and_password.decode().split("\0")[-1]


@dataclass
class FakeSmtp(_Server):
    password: str | None = None
    token: str | None = None
    answers: dict[str, str] = field(default_factory=dict)
    """What to answer to a command instead, by its name. "" closes the connection. "SENT" is the
    answer after a message."""
    sent: list[EmailMessage] = field(default_factory=list)
    raw: list[bytes] = field(default_factory=list)
    envelopes: list[tuple[str, str]] = field(default_factory=list)
    tls: ssl.SSLContext | None = None

    def sent_to(self, address: str) -> list[EmailMessage]:
        return [
            message for (_, to), message in zip(self.envelopes, self.sent, strict=True)
            if to == address
        ]  # fmt: skip

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async def say(line: str) -> None:
            writer.write(line.encode() + b"\r\n")
            await writer.drain()

        await say("220 fake ESMTP")
        sender = recipient = ""
        secure = writer.get_extra_info("ssl_object") is not None
        while line := (await reader.readline()).decode().strip():
            name = line.split(" ")[0].upper()
            if name in self.answers:
                if not self.answers[name]:
                    return
                await say(self.answers[name])
                continue
            match name:
                case "EHLO":
                    writer.write(b"250-fake\r\n")
                    if self.tls and not secure:
                        writer.write(b"250-STARTTLS\r\n")
                    if self.password or self.token:
                        writer.write(b"250-AUTH PLAIN XOAUTH2\r\n")
                    await say("250 8BITMIME")
                case "STARTTLS":
                    assert self.tls
                    await say("220 go")
                    await writer.start_tls(self.tls)
                    secure = True
                case "AUTH":
                    _, kind, value = line.split(" ")
                    given = base64.b64decode(value)
                    proof = f"Bearer {self.token}\x01\x01".encode()
                    if kind == "XOAUTH2" and given.endswith(proof):
                        await say("235 ok")
                    elif kind == "XOAUTH2":
                        await say("334 " + base64.b64encode(b'{"status":"401"}').decode())
                        assert (await reader.readline()) == b"\r\n"
                        await say(f"535 5.7.8 refused {given.decode()[-30:-2]!r}")
                    elif _plain(given) == self.password:
                        await say("235 ok")
                    else:
                        await say(f"535 5.7.8 wrong password {_plain(given)}")
                case "MAIL":
                    sender = re.findall(r"<(.*?)>", line)[0]
                    await say("250 ok")
                case "RCPT":
                    recipient = re.findall(r"<(.*?)>", line)[0]
                    await say("250 ok")
                case "DATA":
                    await say("354 go")
                    data = b""
                    while (part := await reader.readline()) != b".\r\n":
                        data += part.removeprefix(b".") if part.startswith(b"..") else part
                    if "SENT" in self.answers:
                        if not self.answers["SENT"]:
                            return
                        await say(self.answers["SENT"])
                        continue
                    message = message_from_bytes(data, policy=policy.default)
                    assert isinstance(message, EmailMessage)
                    self.sent.append(message)
                    self.raw.append(data)
                    self.envelopes.append((sender, recipient))
                    await say("250 ok")
                case "QUIT":
                    await say("221 bye")
                    return
                case _:
                    await say("250 ok")


@dataclass
class FakeImap(_Server):
    password: str | None = PASSWORD
    token: str | None = None
    folder: str = "INBOX"
    uid_validity: int = 7
    messages: dict[int, tuple[datetime, bytes]] = field(default_factory=dict)
    read: set[int] = field(default_factory=set)
    next_uid: int = 1
    hang_up_at: int | None = None
    """The UID of a message that cannot be fetched."""
    fetched: list[int] = field(default_factory=list)
    plain: bool = True
    tls: ssl.SSLContext | None = None

    def add(self, raw: bytes, at: datetime | None = None) -> int:
        uid, self.next_uid = self.next_uid, self.next_uid + 1
        self.messages[uid] = (at or datetime.now(UTC), raw)
        return uid

    def renumber(self) -> None:
        self.uid_validity += 1
        old, self.messages, self.next_uid = self.messages, {}, 1
        for at, raw in reversed(old.values()):
            self.add(raw, at)

    def _search(self, criteria: str) -> list[int]:
        if match := re.fullmatch(r"UID (\d+):\*", criteria):
            # As the standard says, "*" is the last message, and the order does not matter.
            last = max(self.messages, default=0)
            low, high = sorted((int(match[1]), last))
            return [uid for uid in self.messages if low <= uid <= high]
        day = datetime.strptime(criteria.removeprefix("SINCE "), "%d-%b-%Y").date()  # noqa: DTZ007
        return [uid for uid, (at, _) in self.messages.items() if at.date() >= day]

    def _fetch(self, uids: list[int], wanted: str) -> bytes:
        answer = b""
        for uid in uids:
            if uid not in self.messages:
                continue
            at, raw = self.messages[uid]
            start = f"* {uid} FETCH (UID {uid} ".encode()
            if "INTERNALDATE" in wanted:
                date = at.strftime("%d-%b-%Y %H:%M:%S +0000")
                answer += start + f'INTERNALDATE "{date}")\r\n'.encode()
            elif "RFC822.SIZE" in wanted:
                answer += start + f"RFC822.SIZE {len(raw)})\r\n".encode()
            else:
                limit = re.search(r"<0\.(\d+)>", wanted)
                assert limit and "PEEK" in wanted, "must not mark messages as read"
                self.fetched.append(uid)
                part = raw[: int(limit[1])]
                answer += start + f"BODY[]<0> {{{len(part)}}}\r\n".encode() + part + b")\r\n"
        return answer

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async def say(line: str) -> None:
            writer.write(line.encode() + b"\r\n")
            await writer.drain()

        await say("* OK fake IMAP4rev1")
        while line := (await reader.readline()).decode().strip():
            tag, _, rest = line.partition(" ")
            name, _, arguments = rest.partition(" ")
            match name.upper():
                case "CAPABILITY":
                    plain = " AUTH=PLAIN" if self.plain else ""
                    await say(f"* CAPABILITY IMAP4rev1 STARTTLS{plain} AUTH=XOAUTH2")
                    await say(f"{tag} OK done")
                case "STARTTLS":
                    assert self.tls
                    await say(f"{tag} OK done")
                    await writer.start_tls(self.tls)
                case "LOGIN":
                    ok = f'"{self.password}"' in arguments
                    await say(f"{tag} {'OK done' if ok else 'NO wrong password'}")
                case "AUTHENTICATE":
                    await say("+ ")
                    given = base64.b64decode(await reader.readline())
                    if arguments == "PLAIN":
                        ok = _plain(given) == self.password
                    else:
                        ok = given.decode().endswith(f"Bearer {self.token}\x01\x01")
                        if not ok:
                            await say("+ " + base64.b64encode(b'{"status":"401"}').decode())
                            assert (await reader.readline()) == b"\r\n"
                    await say(f"{tag} {'OK done' if ok else 'NO AUTHENTICATE failed'}")
                case "SELECT" | "EXAMINE":
                    if arguments != f'"{self.folder}"':
                        await say(f"{tag} NO no such folder")
                        continue
                    await say(f"* {len(self.messages)} EXISTS")
                    await say(f"* OK [UIDVALIDITY {self.uid_validity}] ok")
                    await say(f"* OK [UIDNEXT {self.next_uid}] ok")
                    await say(f"{tag} OK [READ-WRITE] done")
                case "UID":
                    command, _, details = arguments.partition(" ")
                    if command == "SEARCH":
                        found = " ".join(map(str, self._search(details)))
                        await say(f"* SEARCH {found}".strip())
                    elif command == "FETCH":
                        numbers, _, wanted = details.partition(" ")
                        uids = [int(number) for number in numbers.split(",")]
                        if self.hang_up_at in uids and "BODY" in wanted:
                            return
                        writer.write(self._fetch(uids, wanted))
                    elif command == "STORE":
                        self.read.add(int(details.partition(" ")[0]))
                    await say(f"{tag} OK done")
                case "LOGOUT":
                    await say("* BYE")
                    await say(f"{tag} OK done")
                    return
                case _:
                    await say(f"{tag} BAD {name}")
