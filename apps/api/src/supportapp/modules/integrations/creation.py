"""Creates the counterpart of a ticket, there or here, and never twice."""

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.core.db import transaction
from supportapp.modules.identity.models import User
from supportapp.modules.integrations import clock
from supportapp.modules.integrations.fields import Fields
from supportapp.modules.integrations.local import Desk, People, change_ticket, local_value
from supportapp.modules.integrations.models import ExternalLink, ImportMode, LogLevel, Review
from supportapp.modules.integrations.queue import wake_ticket
from supportapp.modules.integrations.run import (
    LONG_CALL_SECONDS,
    SETTLE,
    PostponedError,
    Steps,
    call,
)
from supportapp.modules.integrations.texts import marker
from supportapp.modules.integrations.values import (
    ASSIGNEE,
    CUSTOM,
    DESCRIPTION,
    IMPACT,
    PRIORITY,
    REQUESTER,
    STATUS,
    TEAM,
    TITLE,
    TYPE,
    URGENCY,
    CannotTranslateError,
    Rule,
    Value,
    equivalent,
    normalise,
)
from supportapp.modules.projects.models import Priority, Project
from supportapp.modules.tickets.models import Level, Ticket
from supportapp.modules.tickets.service import open_ticket, publish_change
from supportapp_connectors import RemoteRejected, RemoteTicket


CLOCK_DIFFERENCE = timedelta(minutes=2)


class CreationThere:
    """The attempt is recorded before the request. If its answer is lost, the marker tells whether
    it worked, once everything new can certainly be found."""

    def __init__(self, steps: Steps, fields: Fields) -> None:
        self.steps = steps
        self.fields = fields

    async def create(self) -> RemoteTicket | None:
        """None if that is not possible. The reason is then recorded."""
        steps, connector = self.steps, self.steps.connector
        ticket_id = steps.run.ticket_id
        assert ticket_id is not None  # noqa: S101 - a link has at least one side
        scope = steps.project_link.remote_scope
        async with steps.link_step() as (_, link):
            attempts, started_at = link.create_attempts, link.create_started_at
        if attempts:
            found = await call(connector.find_by_marker(scope, marker(ticket_id)))
            if found is not None:
                remote = await call(connector.fetch_ticket(found))
                return await self._adopt(remote, is_answer=False)
            if started_at is not None and steps.read_at < started_at + SETTLE:
                raise PostponedError(started_at + SETTLE)

        await self.fields.find_people(ticket_id, is_new=True)
        values = await self._prepare()
        try:
            remote = await call(
                connector.create_ticket(scope, values, marker(ticket_id)), LONG_CALL_SECONDS
            )
        except RemoteRejected as error:
            await self._refused(error)
            return None
        return await self._adopt(remote, is_answer=True)

    async def _prepare(self) -> dict[str, Value]:
        async with self.steps.ticket_step() as (session, link, ticket):
            rules, _, people = await self.steps.context(session, ticket)
            sending: dict[str, dict[str, Value]] = {}
            problems: dict[str, dict[str, Any]] = {}
            values: dict[str, Value] = {}
            for rule in rules:
                local = local_value(ticket, rule)
                if not rule.outgoing or local is None:
                    continue
                try:
                    sent = self.fields.to_remote(rule, local, None, people)
                except CannotTranslateError as error:
                    if rule.field != REQUESTER:
                        problems[rule.field] = {"text": f"{rule.label}: {error}"}
                    continue
                values[rule.remote_field] = sent
                sending[rule.field] = {"local": local, "remote": sent}
            link.sending, link.problems = sending, problems
            link.create_attempts += 1
            link.create_started_at = clock.now()
        return values

    async def _refused(self, error: RemoteRejected) -> None:
        async with self.steps.ticket_step() as (session, link, ticket):
            link.create_started_at = None
            link.sending = {}
            link.error = f"The ticket could not be created there: {error}"
            self.steps.log(session, link, link.error, ticket, LogLevel.ERROR)
            self.steps.settle(link)
            await publish_change(session, ticket)

    async def _adopt(self, remote: RemoteTicket, *, is_answer: bool) -> RemoteTicket | None:
        """Remember which remote ticket is ours. If it is not the direct answer, people may have
        changed it since it was created."""
        steps = self.steps
        async with steps.ticket_step() as (session, link, ticket):
            # A webhook or the regular search can have been faster than the answer.
            other = await session.scalar(
                select(ExternalLink)
                .where(
                    ExternalLink.connection_id == link.connection_id,
                    ExternalLink.remote_id == remote.id,
                    ExternalLink.id != link.id,
                )
                .with_for_update()
            )
            if other is not None and other.ticket_id is not None:
                link.review = Review.DUPLICATE
                link.create_started_at = None
                message = "The ticket there already belongs to another one here"
                steps.log(session, link, message, ticket, LogLevel.ERROR)
                steps.settle(link)
                await publish_change(session, ticket)
                return None
            if other is not None:
                await session.delete(other)
                await session.flush()
                steps.again = True  # What it was about must not be lost.
            rules, _, _ = await steps.context(session, ticket)
            bases = {}
            for rule in rules:
                if rule.field != REQUESTER:
                    base = _first_base(rule, link, ticket, remote, is_answer=is_answer)
                    if base:
                        bases[rule.field] = base
            link.bases = bases
            link.sending = {}
            link.create_started_at = None
            link.remote_id = steps.run.remote_id = remote.id
            link.remote_key = remote.key[:200]
            link.remote_url = remote.url
            steps.log(session, link, "Created there", ticket)
            await publish_change(session, ticket)
        return remote


def _first_base(
    rule: Rule, link: ExternalLink, ticket: Ticket, remote: RemoteTicket, *, is_answer: bool
) -> dict[str, Value]:
    """A side that is missing counts as changed, so it is copied next."""
    local = local_value(ticket, rule)
    there = normalise(rule, remote.fields.get(rule.remote_field))
    sent = link.sending.get(rule.field)
    if sent is not None:
        if (rule.is_text and is_answer) or equivalent(rule, sent["remote"], there):
            return {"local": sent["local"], "remote": there}
        if rule.is_text:  # Someone has edited it already.
            return {"local": sent["local"], "remote": sent["remote"]}
        return {"remote": there}  # Not reached, such as a status that takes several steps.
    if rule.field in link.problems:
        return {"remote": there}
    if local is None and there is not None:
        return {}  # A default that the remote system has filled in.
    return {"local": local, "remote": there}


class CreationHere:
    def __init__(self, steps: Steps, fields: Fields) -> None:
        self.steps = steps
        self.fields = fields
        self.checked: set[tuple[UUID, datetime]] = set()
        """Unfinished creations that did not create the ticket at hand."""

    async def check_foreign(self, remote: RemoteTicket) -> None:
        """Make sure that a remote ticket without a counterpart was not created by us. Our own
        creation may be unfinished, or its answer lost."""
        steps = self.steps
        async with steps.link_step() as (session, link):
            unfinished = await self._unfinished(session, link)
        for link_id, ticket_id, started_at in unfinished:
            if steps.read_at < started_at + SETTLE:
                raise PostponedError(clock.now() + timedelta(seconds=30))
            found = await call(
                steps.connector.find_by_marker(steps.project_link.remote_scope, marker(ticket_id))
            )
            if found == remote.id:
                await self._hurry(link_id)
                # That one takes the remote ticket over, and this row with it.
                raise PostponedError(clock.now() + SETTLE)
            self.checked.add((link_id, started_at))

    async def _hurry(self, link_id: UUID) -> None:
        async with transaction() as session:
            connection_id = await session.scalar(
                update(ExternalLink)
                .where(ExternalLink.id == link_id)
                .values(due_at=clock.now(), requests=ExternalLink.requests + 1)
                .returning(ExternalLink.connection_id)
            )
            if connection_id is not None:
                await wake_ticket(session, link_id, connection_id)

    async def _unfinished(
        self, session: AsyncSession, link: ExternalLink
    ) -> list[tuple[UUID, UUID, datetime]]:
        """Those that could have created the ticket. One that began after we heard of the ticket
        cannot. A minute is added, because the clocks of our own servers differ a little."""
        rows = await session.execute(
            select(ExternalLink.id, ExternalLink.ticket_id, ExternalLink.create_started_at).where(
                ExternalLink.project_link_id == self.steps.project_link.id,
                ExternalLink.remote_id.is_(None),
                ExternalLink.create_started_at <= link.first_seen_at + timedelta(minutes=1),
            )
        )
        return [
            (link_id, ticket_id, started_at)
            for link_id, ticket_id, started_at in rows
            if ticket_id and started_at and (link_id, started_at) not in self.checked
        ]

    async def recheck(self, session: AsyncSession, link: ExternalLink) -> None:
        """In the transaction that creates the ticket here."""
        if await self._unfinished(session, link):
            raise PostponedError(clock.now() + timedelta(seconds=30))

    def is_wanted(self, remote: RemoteTicket, rules: list[Rule], desk: Desk) -> bool:
        mode = self.steps.project_link.import_mode
        if not self.steps.project_link.direction.incoming:
            return False
        if not self.steps.is_old(remote.created_at) or mode is ImportMode.ALL:
            return True
        if mode is ImportMode.NEW:
            # The remote clock can be behind ours. Rather one too many than one lost.
            return not self.steps.is_old(remote.created_at + CLOCK_DIFFERENCE)
        rule = next((rule for rule in rules if rule.field == STATUS), None)
        status_id = rule and rule.to_local.get(str(remote.fields.get(rule.remote_field)))
        # One that cannot be told is rather imported.
        return not any(
            str(status.id) == status_id and status.category.is_done for status in desk.statuses
        )

    async def create(
        self,
        session: AsyncSession,
        link: ExternalLink,
        actor: User,
        remote: RemoteTicket,
        rules: list[Rule],
        desk: Desk,
        people: People,
    ) -> Ticket:
        values: dict[str, Any] = {}
        problems: dict[str, dict[str, Any]] = {}
        requester = actor
        for rule in rules:
            if not rule.incoming:
                continue
            there = normalise(rule, remote.fields.get(rule.remote_field))
            if rule.field == REQUESTER:
                if isinstance(there, str):
                    user = people.users.get(there)
                    person = remote.people.get(there)
                    requester = user or actor
                    link.remote_requester = person.name[:200] if person and not user else None
                continue
            try:
                values[rule.field] = self.fields.to_local(rule, there, people, desk)
            except CannotTranslateError as error:
                if there is not None:
                    problems[rule.field] = {"text": f"{rule.label}: {error}"}

        def identifier(name: str) -> UUID | None:
            return UUID(values[name]) if values.get(name) else None

        form = [
            row
            for name, row in desk.fields.items()
            if name.startswith(CUSTOM) and values.get(name) is not None
        ]
        ticket = await open_ticket(
            session,
            actor,
            await session.get_one(Project, self.steps.project_link.project_id),
            title=values.get(TITLE) or remote.key,
            description=values.get(DESCRIPTION) or "",
            type_id=identifier(TYPE),
            priority=Priority(values.get(PRIORITY, Priority.NORMAL)),
            impact=Level(values[IMPACT]) if values.get(IMPACT) else None,
            urgency=Level(values[URGENCY]) if values.get(URGENCY) else None,
            form=form,
            values={row.id: values[f"{CUSTOM}{row.id}"] for row in form},
            requester=requester,
            assignee_id=identifier(ASSIGNEE),
            team_id=identifier(TEAM),
        )
        if values.get(STATUS) and values[STATUS] != str(ticket.status.id):
            await change_ticket(session, actor, ticket, {STATUS: values[STATUS]})
        bases: dict[str, dict[str, Any]] = {}
        for rule in rules:
            if rule.field == REQUESTER:
                continue
            bases[rule.field] = {"local": local_value(ticket, rule)}
            # Without a remote value, it is copied as soon as that becomes possible.
            if rule.field not in problems:
                there = normalise(rule, remote.fields.get(rule.remote_field))
                bases[rule.field]["remote"] = there
        link.ticket_id = ticket.id
        link.bases = bases
        link.problems = problems
        for problem in problems.values():
            self.steps.log(session, link, problem["text"], ticket, LogLevel.WARNING)
        self.steps.log(session, link, "Created here", ticket)
        return ticket

    def keep_times(self, ticket: Ticket, remote: RemoteTicket) -> None:
        """An old ticket must not look like today's work."""
        if self.steps.is_old(remote.created_at):
            ticket.created_at = min(remote.created_at, ticket.created_at)
            ticket.updated_at = min(remote.updated_at, ticket.updated_at)
            if ticket.resolved_at is not None:
                ticket.resolved_at = ticket.updated_at
