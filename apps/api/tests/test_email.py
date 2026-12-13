"""Email as a channel: what is sent, what is received, and who may do what with it. Against mail
servers in this process, see `mail_servers.py`."""

import asyncio
import re
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select, text, update

from conftest import World
from mail_servers import PASSWORD, FakeImap, FakeSmtp
from supportapp.core.config import get_settings
from supportapp.core.db import transaction
from supportapp.core.jobs import job_app
from supportapp.modules.email import inbox, outbox, tasks
from supportapp.modules.email.models import (
    IncomingEmail,
    IncomingState,
    OutgoingEmail,
    OutgoingState,
)
from supportapp.modules.email.outbox import queue_email
from supportapp.modules.email.parse import File, parse
from supportapp.modules.identity.models import User
from supportapp.modules.tickets.access import get_ticket
from supportapp.modules.tickets.attachments import store_attachment

ADDRESS = "support@example.com"


def settings(smtp: FakeSmtp, imap: FakeImap) -> dict[str, object]:
    return {
        "address": ADDRESS, "name": "Example support", "project": "SUP",
        "smtp_host": "127.0.0.1", "smtp_port": smtp.port, "smtp_tls": "none",
        "imap_host": "127.0.0.1", "imap_port": imap.port, "imap_tls": "none",
        "sign_in": "password", "secret": PASSWORD,
    }  # fmt: skip


@dataclass
class Post:
    """The mail servers, and a mailbox on them."""

    world: World
    smtp: FakeSmtp
    imap: FakeImap
    mailbox_id: str

    async def change(self, **changes: object) -> None:
        response = await self.world["admin"].put(
            f"/api/v1/email/mailboxes/{self.mailbox_id}",
            json=settings(self.smtp, self.imap) | changes,
        )
        assert response.status_code == 200, response.text

    async def mailbox(self) -> dict[str, Any]:
        rows = (await self.world["admin"].get("/api/v1/email/mailboxes")).json()
        result: dict[str, Any] = next(row for row in rows if row["id"] == self.mailbox_id)
        return result

    async def problems(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = (
            await self.world["admin"].get("/api/v1/email/problems")
        ).json()
        return result

    async def deliver(self) -> None:
        """Send everything that is queued."""
        async with transaction() as session:
            ids = list(
                await session.scalars(
                    select(OutgoingEmail.id)
                    .where(OutgoingEmail.state == OutgoingState.QUEUED)
                    .order_by(OutgoingEmail.id)
                )
            )
            await session.execute(
                update(OutgoingEmail)
                .where(OutgoingEmail.id.in_(ids))
                .values(next_attempt_at=datetime.now(UTC))
            )
        for message_id in ids:
            await outbox.send_queued(message_id)

    async def receive(self, *messages: bytes) -> None:
        for raw in messages:
            self.imap.add(raw)
        await inbox.receive(UUID(self.mailbox_id))

    async def retry_now(self) -> None:
        async with transaction() as session:
            await session.execute(update(IncomingEmail).values(next_attempt_at=datetime.now(UTC)))
        await inbox.receive(UUID(self.mailbox_id))

    async def rows(self) -> list[IncomingEmail]:
        async with transaction() as session:
            return list(await session.scalars(select(IncomingEmail).order_by(IncomingEmail.id)))

    async def ticket(self, key: str) -> dict[str, Any]:
        result: dict[str, Any] = (await self.world["admin"].get(f"/api/v1/tickets/{key}")).json()
        return result

    async def comments(self, key: str) -> list[dict[str, Any]]:
        response = await self.world["admin"].get(f"/api/v1/tickets/{key}/comments")
        comments: list[dict[str, Any]] = response.json()
        return comments

    async def files(self, key: str) -> list[dict[str, Any]]:
        response = await self.world["admin"].get(f"/api/v1/tickets/{key}/attachments")
        files: list[dict[str, Any]] = response.json()
        return files

    async def tickets(self) -> list[dict[str, Any]]:
        """Oldest first."""
        response = await self.world["admin"].get("/api/v1/tickets?sort=created")
        tickets: list[dict[str, Any]] = response.json()["items"]
        return tickets[::-1]

    async def requesters(self) -> list[str]:
        return [ticket["requester"]["name"] for ticket in await self.tickets()]

    async def reply(self, name: str, key: str, body: str, visibility: str = "public") -> None:
        response = await self.world[name].post(
            f"/api/v1/tickets/{key}/comments", json={"body": body, "visibility": visibility}
        )
        assert response.status_code == 201, response.text

    async def ask(self, name: str = "agent") -> tuple[str, EmailMessage]:
        """A ticket, and the email to a member of staff about it."""
        key = await self.world.ticket()
        async with transaction() as session:
            user = await session.get_one(User, UUID(self.world.ids[name]))
            admin = await session.get_one(User, UUID(self.world.ids["admin"]))
            ticket = await get_ticket(session, admin, key)
            await queue_email(session, user, "The customer wrote", "Text", ticket=ticket)
        await self.deliver()
        return key, self.smtp.sent_to(f"{name}@example.com")[-1]


@pytest.fixture
async def post(world: World) -> AsyncGenerator[Post]:
    smtp, imap = FakeSmtp(password=PASSWORD), FakeImap()
    async with smtp.running(), imap.running():
        response = await world["admin"].post("/api/v1/email/mailboxes", json=settings(smtp, imap))
        assert response.status_code == 201, response.text
        yield Post(world, smtp, imap, response.json()["id"])


_numbers = iter(range(1_000_000))


def mail(
    sender: str,
    body: str = "It is broken.",
    *,
    subject: str = "Printer",
    answers: EmailMessage | None = None,
    files: dict[str, bytes] | None = None,
    message_id: str = "",
    **headers: str,
) -> bytes:
    """`sender` is a login, or a whole header."""
    message = EmailMessage()
    message["From"] = sender if "<" in sender else f"Some One <{sender}@example.com>"
    message["To"] = ADDRESS
    message["Subject"] = subject
    message["Message-ID"] = message_id or f"<m{next(_numbers)}@client.example>"
    if answers is not None:
        parent = str(answers["Message-ID"])
        message["In-Reply-To"] = parent
        message["References"] = f"{answers['References'] or ''} {parent}".strip()
    for name, value in headers.items():
        message[name.replace("_", "-")] = value
    message.set_content(body)
    for name, content in (files or {}).items():
        message.add_attachment(content, maintype="application", subtype="pdf", filename=name)
    return message.as_bytes()


def body_of(message: EmailMessage, kind: str = "plain") -> str:
    part = message.get_body((kind,))
    assert part is not None
    content: str = part.get_content()
    return content


# The whole way


async def test_an_email_becomes_a_ticket_and_replies_stay_on_one_thread(post: Post) -> None:
    await post.receive(mail("customer", message_id="<first@client.example>"))
    [ticket] = await post.tickets()
    assert (ticket["title"], ticket["requester"]["name"]) == ("Printer", "customer")
    assert ticket["customer_org"]["name"] == "Acme"
    key = ticket["key"]

    await post.deliver()
    [confirmation] = post.smtp.sent
    assert confirmation["In-Reply-To"] == "<first@client.example>"
    assert confirmation["Auto-Submitted"] == "auto-replied"
    assert confirmation["Subject"] == f"[{key}] Printer"
    assert "It is broken" not in body_of(confirmation)

    await post.receive(mail("customer", "Any news?", answers=confirmation, subject="other"))
    await post.reply("agent", key, "Is it **on**?")
    await post.world.set_status(key, "Waiting")
    await post.deliver()
    question = post.smtp.sent[-1]
    assert str(confirmation["Message-ID"]) in question["References"]
    assert "<first@client.example>" in question["References"]
    assert "<strong>on</strong>" in body_of(question, "html")
    assert f"/portal/requests/{key}" in body_of(question)
    assert question["To"] == "customer <customer@example.com>"
    assert question["From"] == f"Example support <{ADDRESS}>"

    await post.receive(
        mail(
            "customer",
            "It was off.\n\nOn Mon, 14 Dec 2026 at 9:12, Support <support@example.com> wrote:\n\n"
            "> Is it on?",
            answers=question,
        )
    )
    comments = await post.comments(key)
    assert [(c["author"]["name"], c["body"], c["visibility"]) for c in comments] == [
        ("customer", "Any news?", "public"),
        ("agent", "Is it **on**?", "public"),
        ("customer", "It was off.", "public"),
    ]
    assert len(await post.tickets()) == 1
    assert (await post.ticket(key))["status"]["category"] == "open"
    assert post.imap.read == {1, 2, 3}


# What is sent


async def queued() -> list[tuple[str, str]]:
    async with transaction() as session:
        rows = await session.execute(
            select(User.name, OutgoingEmail.kind)
            .join(OutgoingEmail, OutgoingEmail.recipient_id == User.id)
            .order_by(OutgoingEmail.id)
        )
        return [(name, kind.value) for name, kind in rows]


async def test_only_what_concerns_the_customer_is_sent(post: Post) -> None:
    world = post.world
    key = await world.ticket()
    assert await queued() == [("customer", "confirmation")]
    await post.reply("agent", key, "Secret", "internal")
    await post.reply("customer", key, "My own words")
    await post.reply("colleague", key, "Words of a colleague")
    files = {"file": ("a.txt", b"hi")}
    url = f"/api/v1/tickets/{key}/attachments"
    await world["agent"].post(url, files=files, data={"visibility": "internal"})
    await world["customer"].post(url, files=files, data={"visibility": "public"})
    assert len(await queued()) == 1

    await post.reply("agent", key, "An answer")
    assert (await queued())[1:] == [("customer", "message")]
    for _ in range(3):
        await world["agent"].post(url, files=files, data={"visibility": "public"})
    assert (await queued())[2:] == [("customer", "files")], "one for all of them"

    # Staff are told by someone else, and customers nothing about what they cannot open.
    own = await world.ticket(by="agent")
    await post.reply("agent2", own, "Hi")
    hidden = await world.ticket(by="agent", project="OPS", requester_id=world.ids["customer"])
    await post.reply("agent", hidden, "Hi")
    assert len(await queued()) == 3

    await world["admin"].patch(f"/api/v1/users/{world.ids['customer']}", json={"is_active": False})
    await post.reply("agent", key, "Nobody hears this")
    assert len(await queued()) == 3
    await post.deliver()
    assert post.smtp.sent == [], "not even what was queued before"


async def test_nothing_is_queued_without_a_mailbox(world: World) -> None:
    await world.ticket()
    assert await queued() == []


async def test_confirmations_end_when_two_machines_answer_each_other(post: Post) -> None:
    for _ in range(12):
        await post.world.ticket()
    assert len(await queued()) == 10


async def test_the_mailbox_of_the_project_is_used(post: Post) -> None:
    other = settings(post.smtp, post.imap) | {
        "address": "other@example.com", "project": None, "imap_host": "", "is_default": True,
    }  # fmt: skip
    response = await post.world["admin"].post("/api/v1/email/mailboxes", json=other)
    assert response.status_code == 201, response.text
    ops_key = await post.world.ticket("agent", project="OPS")
    sup_key = await post.world.ticket("agent")
    async with transaction() as session:
        agent = await session.get_one(User, UUID(post.world.ids["agent"]))
        ops = await get_ticket(session, agent, ops_key)
        sup = await get_ticket(session, agent, sup_key)
        await queue_email(session, agent, "One\r\nBcc: evil@example.org", "x", ticket=sup)
        await queue_email(session, agent, "Two", "x", ticket=ops)
        await queue_email(session, agent, "Three", "x")
    await post.deliver()
    sent = post.smtp.sent_to("agent@example.com")
    assert [(m["Subject"], m["From"].addresses[0].addr_spec) for m in sent] == [
        (f"[{sup_key}] One Bcc: evil@example.org", ADDRESS),
        (f"[{ops_key}] Two", "other@example.com"),
        ("Three", "other@example.com"),
    ]
    assert sent[0]["Bcc"] is None
    assert "do not reply" in body_of(sent[1])
    assert len({m["Message-ID"] for m in sent}) == 3


async def outgoing() -> OutgoingEmail:
    async with transaction() as session:
        return (await session.scalars(select(OutgoingEmail))).one()


async def test_temporary_failures_are_tried_again_and_permanent_ones_are_not(post: Post) -> None:
    await post.world.ticket()
    post.smtp.answers["RCPT"] = "450 4.2.1 mailbox busy"
    await post.deliver()
    row = await outgoing()
    assert (row.state, row.attempts) == (OutgoingState.QUEUED, 1)
    assert row.next_attempt_at > datetime.now(UTC) + timedelta(seconds=50)
    assert row.error == "450 4.2.1 mailbox busy"
    await outbox.send_queued(row.id)
    assert (await outgoing()).attempts == 1, "it is too early"

    post.smtp.answers["RCPT"] = "550 5.1.1 no such user"
    await post.deliver()
    row = await outgoing()
    assert (row.state, row.error) == (OutgoingState.FAILED, "550 5.1.1 no such user")
    assert (await post.mailbox())["sending_error"] is None, "the server itself works"

    [problem] = await post.problems()
    assert (problem["direction"], problem["other"]) == ("outgoing", "customer@example.com")
    assert (problem["reason"], problem["next_attempt_at"]) == ("550 5.1.1 no such user", None)
    post.smtp.answers.clear()
    url = f"/api/v1/email/problems/outgoing/{problem['id']}/retry"
    assert (await post.world["admin"].post(url)).status_code == 204
    await post.deliver()
    assert len(post.smtp.sent) == 1
    assert await post.problems() == []
    assert (await post.world["admin"].post(url)).status_code == 404, "it has been sent"


async def test_a_message_that_is_not_taken_is_tried_again(post: Post) -> None:
    """The server may have it nevertheless. The Message-ID lets it recognise the second one."""
    await post.world.ticket()
    post.smtp.answers["SENT"] = ""
    await post.deliver()
    row = await outgoing()
    assert row.state is OutgoingState.QUEUED
    assert "closed the connection" in (row.error or "")
    post.smtp.answers["SENT"] = "554 5.7.1 this is spam"
    await post.deliver()
    assert (await outgoing()).state is OutgoingState.FAILED


async def test_a_wrong_password_holds_messages_back_without_losing_them(post: Post) -> None:
    await post.world.ticket()
    post.smtp.password = "changed"  # noqa: S105
    for _ in range(3):
        await post.deliver()
    row = await outgoing()
    assert row.state is OutgoingState.QUEUED
    error = (await post.mailbox())["sending_error"]
    assert "refused the sign-in" in error
    assert PASSWORD not in error + (row.error or ""), "the server repeats it"
    post.smtp.password = PASSWORD
    await post.deliver()
    assert len(post.smtp.sent) == 1
    assert (await post.mailbox())["sending_error"] is None


async def test_attempts_end(post: Post) -> None:
    await post.world.ticket()
    post.smtp.answers["MAIL"] = "421 go away"
    for _ in range(outbox.MAX_ATTEMPTS + 2):
        await post.deliver()
    row = await outgoing()
    assert (row.state, row.attempts) == (OutgoingState.FAILED, outbox.MAX_ATTEMPTS)


async def test_a_message_is_sent_once_whatever_happens_to_the_worker(post: Post) -> None:
    await post.world.ticket()
    row = await outgoing()
    await asyncio.gather(*(outbox.send_queued(row.id) for _ in range(4)))
    await outbox.send_queued(row.id)
    assert len(post.smtp.sent) == 1
    assert (await outgoing()).body == ""

    # A worker that died while sending. Nobody knows how far it came.
    async with transaction() as session:
        await session.execute(
            update(OutgoingEmail).values(
                state=OutgoingState.SENDING,
                next_attempt_at=datetime.now(UTC) + timedelta(minutes=5),
            )
        )
    await outbox.send_queued(row.id)
    assert len(post.smtp.sent) == 1, "it may still be at work"
    assert await outbox.due_messages(10) == []
    async with transaction() as session:
        await session.execute(
            update(OutgoingEmail).values(next_attempt_at=datetime.now(UTC) - timedelta(minutes=1))
        )
    assert [message_id for message_id, _ in await outbox.due_messages(10)] == [row.id]
    await outbox.send_queued(row.id)
    assert len(post.smtp.sent) == 2
    assert len({message["Message-ID"] for message in post.smtp.sent}) == 1


async def test_the_jobs_do_all_this_by_themselves(post: Post) -> None:
    post.imap.add(mail("customer"))
    async with job_app.open_async():
        await tasks.receive_all(0)
        await tasks.receive_all(0)  # The first one still waits, so this adds nothing.
        async with transaction() as session:
            waiting = await session.scalar(
                text(
                    "SELECT count(*) FROM procrastinate_jobs"
                    " WHERE task_name = 'email.receive' AND status = 'todo'"
                )
            )
        assert waiting == 1
        for _ in range(2):  # Receiving queues the confirmation.
            await job_app.run_worker_async(
                wait=False, install_signal_handlers=False, delete_jobs="always"
            )
        assert [message["Subject"] for message in post.smtp.sent] == ["[SUP-1] Printer"]
        # Without the job that came with the message.
        async with transaction() as session:
            await session.execute(
                update(OutgoingEmail).values(
                    state=OutgoingState.QUEUED,
                    next_attempt_at=datetime.now(UTC) - timedelta(minutes=1),
                )
            )
        await tasks.send_due(0)
        await tasks.send_due(0)
        await job_app.run_worker_async(
            wait=False, install_signal_handlers=False, delete_jobs="always"
        )
        assert len(post.smtp.sent) == 2


async def test_old_messages_are_forgotten_unless_they_belong_to_a_ticket(post: Post) -> None:
    await post.receive(mail("customer"), mail("outsider", Precedence="bulk"))
    async with transaction() as session:
        old = datetime.now(UTC) - timedelta(days=100)
        await session.execute(update(IncomingEmail).values(created_at=old))
        await session.execute(update(OutgoingEmail).values(created_at=old))
    await tasks.delete_old(0)
    assert [row.sender for row in await post.rows()] == ["customer@example.com"]
    await outgoing()


async def test_messages_outlive_their_mailbox(post: Post) -> None:
    await post.world.ticket()
    admin = post.world["admin"]
    spare = settings(post.smtp, post.imap) | {"address": "spare@example.com", "imap_host": ""}
    assert (await admin.post("/api/v1/email/mailboxes", json=spare)).status_code == 201
    url = f"/api/v1/email/mailboxes/{post.mailbox_id}"
    assert (await admin.delete(url)).status_code == 204
    await post.deliver()
    assert post.smtp.envelopes == [("spare@example.com", "customer@example.com")]


# Who may do what


async def test_staff_are_believed_only_if_they_have_an_email_of_ours(post: Post) -> None:
    key, notice = await post.ask()
    assert "internal note" in body_of(notice)
    confirmation = post.smtp.sent_to("customer@example.com")[-1]
    await post.receive(
        mail("agent", "real", answers=notice),
        # Forged: with the key, with what the customer knows, and with what another agent knows.
        mail("agent", "forged 1", subject=f"Re: [{key}] x"),
        mail("agent", "forged 2", answers=confirmation),
        mail("admin", "forged 3", answers=notice),
    )
    comments = await post.comments(key)
    assert [
        (c["body"], c["author"]["name"], c["author_name"], c["visibility"]) for c in comments
    ] == [
        ("real", "agent", None, "internal"),
        ("forged 1", "Email", "Some One <agent@example.com>", "internal"),
        ("forged 2", "Email", "Some One <agent@example.com>", "internal"),
        ("forged 3", "Email", "Some One <admin@example.com>", "internal"),
    ]
    assert (await post.world["customer"].get(f"/api/v1/tickets/{key}/comments")).json() == []


async def test_staff_can_answer_customers_if_the_mailbox_allows_it(post: Post) -> None:
    await post.change(staff_can_reply=True)
    key, notice = await post.ask()
    assert "sent to the customer" in body_of(notice)
    before = len(post.smtp.sent_to("customer@example.com"))
    await post.receive(
        mail("agent", "real", answers=notice), mail("agent", "forged", subject=f"[{key}]")
    )
    comments = await post.comments(key)
    assert [(c["body"], c["visibility"]) for c in comments] == [
        ("real", "public"),
        ("forged", "internal"),
    ]
    await post.deliver()
    assert len(post.smtp.sent_to("customer@example.com")) == before + 1


async def test_staff_who_lost_access_are_not_believed(post: Post) -> None:
    key, notice = await post.ask()
    await post.world["admin"].put(
        f"/api/v1/users/{post.world.ids['agent']}/project-access",
        json={"all_projects": False, "projects": ["OPS"]},
    )
    await post.receive(mail("agent", "late", answers=notice))
    [comment] = await post.comments(key)
    assert (comment["author"]["name"], comment["visibility"]) == ("Email", "internal")


async def test_strangers_in_a_thread_are_quoted_internally(post: Post) -> None:
    key = await post.world.ticket()
    await post.deliver()
    confirmation = post.smtp.sent[-1]
    await post.world.set_status(key, "Waiting")
    await post.receive(
        mail(
            "Otto <otto@elsewhere.example>",
            "I can help",
            answers=confirmation,
            files={"a.pdf": b"x"},
        ),
        mail("outsider", "Me too", answers=confirmation),
    )
    assert [(c["author_name"], c["visibility"]) for c in await post.comments(key)] == [
        ("Otto <otto@elsewhere.example>", "internal"),
        ("Some One <outsider@example.com>", "internal"),
    ]
    assert [(f["filename"], f["visibility"], f["author_name"]) for f in await post.files(key)] == [
        ("a.pdf", "internal", "Otto <otto@elsewhere.example>")
    ]
    assert (await post.ticket(key))["status"]["category"] == "open", "somebody must look at it"
    assert len(await post.tickets()) == 1


async def test_the_key_in_the_subject_only_counts_for_those_who_see_the_ticket(post: Post) -> None:
    await post.change(accept_unknown=True)
    key = await post.world.ticket()
    subject = f"AW: [{key}] Broken"
    await post.receive(
        mail("colleague", "mine too", subject=subject),
        mail("outsider", "what is this?", subject=subject),
        mail("Eve <eve@elsewhere.example>", "let me in", subject=subject),
    )
    assert [c["author"]["name"] for c in await post.comments(key)] == ["colleague"]
    assert await post.requesters() == ["customer", "outsider", "Eve"]


async def test_unknown_people_need_permission(post: Post) -> None:
    await post.receive(mail("Neue Kundin <New@Elsewhere.example>"))
    assert await post.tickets() == []
    [problem] = await post.problems()
    assert (problem["direction"], problem["other"]) == ("incoming", "new@elsewhere.example")
    assert "no account" in problem["reason"]

    await post.change(accept_unknown=True)
    admin = post.world["admin"]
    url = f"/api/v1/email/problems/incoming/{problem['id']}/retry"
    assert (await admin.post(url)).status_code == 204
    await post.receive()
    assert await post.requesters() == ["Neue Kundin"]
    users = (await admin.get("/api/v1/users?q=elsewhere")).json()
    assert [(user["role"], user["customer_org"]) for user in users] == [("customer", None)]
    assert await post.problems() == []
    assert (await admin.post(url)).status_code == 404


async def test_staff_open_tickets_under_the_name_of_the_application(post: Post) -> None:
    await post.receive(mail("agent", files={"a.pdf": b"x"}))
    [ticket] = await post.tickets()
    key = ticket["key"]
    assert ticket["requester"]["name"] == "agent"
    history = (await post.world["admin"].get(f"/api/v1/tickets/{key}/history")).json()
    assert history[0]["actor"]["name"] == "Email"
    [file] = await post.files(key)
    assert (file["author"]["name"], file["author_name"]) == ("Email", "agent")

    # The requester hears of it, and can answer like any other.
    await post.deliver()
    confirmation = post.smtp.sent_to("agent@example.com")[-1]
    await post.receive(mail("agent", "more", answers=confirmation))
    [comment] = await post.comments(key)
    assert (comment["author"]["name"], comment["visibility"]) == ("agent", "public")


async def test_deactivated_people_and_closed_projects_are_refused(post: Post) -> None:
    world = post.world
    await world["admin"].patch(f"/api/v1/users/{world.ids['loner']}", json={"is_active": False})
    await post.receive(mail("loner"))
    await post.change(project="OPS")
    await post.receive(mail("customer"))
    assert await post.tickets() == []
    assert [row.reason for row in await post.rows()] == [
        "the account of the sender is deactivated",
        "the project OPS is not open to customers",
    ]


async def test_an_answer_to_a_closed_ticket_opens_a_new_one(post: Post) -> None:
    key = await post.world.ticket()
    await post.deliver()
    assert (await post.world.set_status(key, "Closed")).status_code == 200
    await post.receive(
        mail("customer", "Again!", answers=post.smtp.sent[-1], subject=f"Re: [{key}] Broken")
    )
    old, new = await post.tickets()
    assert (old["status"]["category"], new["title"]) == ("closed", "Broken")
    description = (await post.ticket(new["key"]))["description"]
    assert description == (
        f"Continues [{key}](http://localhost:8080/portal/requests/{key}).\n\nAgain!"
    )
    assert await post.comments(key) == []


async def test_a_resolved_ticket_is_opened_again(post: Post) -> None:
    key = await post.world.ticket()
    await post.deliver()
    await post.world.set_status(key, "Resolved")
    await post.receive(mail("customer", "Not yet", answers=post.smtp.sent[-1]))
    assert (await post.ticket(key))["status"]["category"] == "open"


async def test_a_replaced_message_id_does_not_break_the_thread(post: Post) -> None:
    """Some servers give messages their own. Mail programs repeat the references, too."""
    key, notice = await post.ask()
    notice.replace_header("Message-ID", "<replaced@relay.example>")
    await post.receive(mail("agent", "real", answers=notice))
    [comment] = await post.comments(key)
    assert comment["author"]["name"] == "agent"


async def test_nobody_learns_the_message_ids_of_others(post: Post) -> None:
    key, notice = await post.ask()
    await post.receive(mail("agent", "note", answers=notice, message_id="<staff@client.example>"))
    await post.reply("agent", key, "Hi")
    await post.deliver()
    secrets = [str(notice["Message-ID"])[1:20], "staff@client.example"]
    for message in post.smtp.sent_to("customer@example.com"):
        assert not any(secret in message.as_string() for secret in secrets)


# Automatic messages and floods


async def test_automatic_messages_are_ignored(post: Post) -> None:
    key = await post.world.ticket()
    await post.deliver()
    confirmation = post.smtp.sent[-1]
    ours = mail("Support <someone@relay.example>", message_id=str(confirmation["Message-ID"]))
    await post.receive(
        mail("customer", "I am away", answers=confirmation, Auto_Submitted="auto-replied"),
        mail("customer", "News", Precedence="bulk"),
        mail(f"Support <{ADDRESS}>"),
        confirmation.as_bytes(),
        ours,
    )
    assert len(await post.tickets()) == 1
    assert await post.comments(key) == []
    assert {row.state for row in await post.rows()} == {IncomingState.IGNORED}
    assert await post.problems() == []


async def test_a_bounce_shows_up_as_a_failure(post: Post) -> None:
    await post.world.ticket()
    await post.deliver()
    original = post.smtp.sent[-1]["Message-ID"]
    await post.receive(
        (
            "From: MAILER-DAEMON@mx.example\nMessage-ID: <b@mx>\nMIME-Version: 1.0\n"
            'Content-Type: multipart/report; report-type=delivery-status; boundary="b"\n\n'
            "--b\nContent-Type: message/delivery-status\n\nReporting-MTA: dns; mx\n\n"
            "Final-Recipient: rfc822; customer@example.com\nAction: failed\n\n"
            f"--b\nContent-Type: message/rfc822\n\nMessage-ID: {original}\nSubject: x\n\nx\n"
            "--b--\n"
        ).encode()
    )
    [problem] = await post.problems()
    assert (problem["direction"], problem["other"]) == ("outgoing", "customer@example.com")


async def test_a_flood_from_one_sender_is_stopped(
    post: Post, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(inbox, "MAX_PER_SENDER_PER_HOUR", 3)
    await post.receive(*(mail("customer") for _ in range(5)), mail("outsider"))
    assert await post.requesters() == ["customer"] * 3 + ["outsider"]
    assert [row.state for row in await post.rows()].count(IncomingState.REFUSED) == 2


# Exactly once


async def test_every_message_is_handled_once(post: Post) -> None:
    raw = mail("customer", message_id="<same@client.example>")
    await post.receive(raw, mail("outsider"))
    await post.receive()
    await post.receive(raw)  # Delivered again under another number.
    assert await post.requesters() == ["customer", "outsider"]
    assert post.imap.fetched == [1, 2, 3]

    post.imap.renumber()
    await post.receive(mail("loner"))
    assert await post.requesters() == ["customer", "outsider", "loner"]
    await post.receive()
    assert len(post.imap.fetched) == 3 + 4


async def test_what_was_there_before_is_left_alone(post: Post) -> None:
    post.imap.add(mail("customer"), datetime.now(UTC) - timedelta(days=2))
    post.imap.add(mail("customer"), datetime.now(UTC) - timedelta(minutes=30))
    await post.receive(mail("outsider"))
    assert await post.requesters() == ["outsider"]


async def test_folders_with_any_name(post: Post) -> None:
    await post.change(imap_folder='Küche & "Co"')
    await post.receive()
    assert "cannot be opened" in (await post.mailbox())["receiving_error"]
    post.imap.folder = 'K&APw-che &- \\"Co\\"'
    await post.receive(mail("customer"))
    assert (await post.mailbox())["receiving_error"] is None
    assert len(await post.tickets()) == 1


async def test_two_workers_at_once(post: Post) -> None:
    for name in ("customer", "outsider", "loner"):
        post.imap.add(mail(name, files={"a.pdf": b"x", "b.pdf": b"y"}))
    await asyncio.gather(*(inbox.receive(UUID(post.mailbox_id)) for _ in range(3)))
    await post.retry_now()
    tickets = await post.tickets()
    assert len(tickets) == 3
    for ticket in tickets:
        files = await post.files(ticket["key"])
        assert [file["filename"] for file in files] == ["a.pdf", "b.pdf"]
    assert {row.state for row in await post.rows()} == {IncomingState.DONE}


async def test_a_slow_worker_does_not_store_a_file_again(post: Post) -> None:
    await post.receive(mail("customer", files={"a.pdf": b"x"}))
    [row] = await post.rows()
    await inbox._store_file(row.id, 0, File("a.pdf", "application/pdf", b"x", inline=False))
    assert len(await post.files((await post.tickets())[0]["key"])) == 1


async def test_one_message_in_two_mailboxes_is_one_ticket(post: Post) -> None:
    other = settings(post.smtp, post.imap) | {"address": "sales@example.com"}
    response = await post.world["admin"].post("/api/v1/email/mailboxes", json=other)
    post.imap.add(mail("customer"))
    await asyncio.gather(
        inbox.receive(UUID(post.mailbox_id)), inbox.receive(UUID(response.json()["id"]))
    )
    assert len(await post.tickets()) == 1


async def test_a_message_that_cannot_be_read_holds_up_nothing(
    post: Post, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fragile(raw: bytes, own: list[str]) -> Any:
        if b"poison" in raw:
            raise RecursionError
        return parse(raw, own)

    monkeypatch.setattr("supportapp.modules.email.inbox.parse", fragile)
    await post.receive(mail("customer", "poison"), mail("outsider"))
    assert await post.requesters() == ["outsider"]
    for _ in range(inbox.MAX_ATTEMPTS + 2):
        await post.retry_now()
    bad = (await post.rows())[0]
    assert (bad.state, bad.attempts) == (IncomingState.FAILED, inbox.MAX_ATTEMPTS)
    [problem] = await post.problems()
    assert (problem["direction"], problem["next_attempt_at"]) == ("incoming", None)


async def test_a_message_that_kills_the_worker_is_given_up(post: Post) -> None:
    await post.receive(mail("customer"))
    async with transaction() as session:
        await session.execute(
            update(IncomingEmail).values(state=IncomingState.PENDING, attempts=inbox.MAX_ATTEMPTS)
        )
    await post.retry_now()
    assert (await post.rows())[0].state is IncomingState.FAILED


async def test_a_message_that_was_deleted_meanwhile(post: Post) -> None:
    post.imap.hang_up_at = 1
    await post.receive(mail("customer"))
    post.imap.messages.clear()
    await post.retry_now()
    [problem] = await post.problems()
    assert problem["reason"] == "it is no longer in the mailbox"


async def test_a_server_that_hangs_up_is_tried_again(post: Post) -> None:
    post.imap.hang_up_at = 1
    await post.receive(mail("customer"), mail("outsider"))
    assert await post.tickets() == []
    assert (await post.mailbox())["receiving_error"]
    await post.receive()  # The first one waits, so the second one gets through.
    assert await post.requesters() == ["outsider"]
    post.imap.hang_up_at = None
    await post.retry_now()
    assert await post.requesters() == ["outsider", "customer"]
    assert (await post.mailbox())["receiving_error"] is None


async def test_files_continue_where_they_stopped(
    post: Post, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0

    async def unreliable(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("storage is down")
        return await store_attachment(*args, **kwargs)

    monkeypatch.setattr("supportapp.modules.email.inbox.store_attachment", unreliable)
    files = {"1.pdf": b"1", "2.pdf": b"2", "3.pdf": b"3"}
    await post.receive(mail("customer", files=files))
    [ticket] = await post.tickets()
    assert (await post.rows())[0].state is IncomingState.PENDING
    await post.retry_now()
    stored = await post.files(ticket["key"])
    assert [file["filename"] for file in stored] == ["1.pdf", "2.pdf", "3.pdf"]
    content = await post.world["customer"].get(f"/api/v1/attachments/{stored[1]['id']}/content")
    assert content.content == b"2"
    assert len(await post.tickets()) == 1


async def test_what_is_too_large_is_named(post: Post, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "max_attachment_mb", 1)
    big = b"x" * (1024 * 1024 + 1)
    await post.receive(mail("customer", files={"big.pdf": big, "small.pdf": b"x"}))
    monkeypatch.setattr(inbox, "MAX_RAW", 100_000)
    monkeypatch.setattr(inbox, "BEGINNING", 50_000)
    await post.receive(mail("customer", "The text", files={"big.pdf": big}))
    await post.receive(mail("customer", "word " * 12_000))
    with_big, cut, long = [await post.ticket(t["key"]) for t in await post.tickets()]
    assert with_big["description"].endswith("missing: big.pdf*")
    assert [file["filename"] for file in await post.files(with_big["key"])] == ["small.pdf"]
    assert cut["description"] == ("The text\n\n*The email was too large. Its files are missing.*")
    assert await post.files(cut["key"]) == []
    assert [file["filename"] for file in await post.files(long["key"])] == ["email.md"]


async def test_the_picture_of_a_signature_is_stored_once(post: Post) -> None:
    def with_logo(subject: str) -> bytes:
        message = EmailMessage()
        message["From"] = "customer@example.com"
        message["Subject"] = subject
        message["Message-ID"] = f"<logo{next(_numbers)}@x>"
        message.set_content("<p>Hi</p><img src='cid:logo'>", subtype="html")
        message.add_related(b"p" * 9000, "image", "png", cid="<logo>", filename="logo.png")
        return message.as_bytes()

    await post.receive(with_logo("Hi"))
    [ticket] = await post.tickets()
    await post.receive(with_logo(f"[{ticket['key']}] Hi"))
    assert len(await post.comments(ticket["key"])) == 1
    assert [file["filename"] for file in await post.files(ticket["key"])] == ["logo.png"]


async def test_long_message_ids_stay_whole(post: Post) -> None:
    raw = re.sub(rb"Message-ID: .*\n", b"Message-ID: <" + b"i" * 120 + b"@x>\n", mail("customer"))
    await post.receive(raw)
    await post.deliver()
    assert ("In-Reply-To: <" + "i" * 120 + "@x>") in post.smtp.raw[-1].decode()


async def test_an_email_without_text_or_subject(post: Post) -> None:
    await post.receive(mail("customer", "", subject="", files={"a.pdf": b"x"}))
    [ticket] = await post.tickets()
    assert ticket["title"] == "(no subject)"
    await post.receive(mail("customer", " ", subject=f"[{ticket['key']}]"))
    [comment] = await post.comments(ticket["key"])
    assert comment["body"] == "*This email has no text.*"
