"""Compares the fields of a linked ticket and copies what has changed."""

from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.core.db import transaction
from supportapp.modules.identity.models import User
from supportapp.modules.integrations import clock
from supportapp.modules.integrations.local import (
    Desk,
    People,
    change_ticket,
    describe_value,
    last_changed,
    local_value,
    remember_people,
)
from supportapp.modules.integrations.models import (
    ConflictRule,
    ExternalLink,
    LogLevel,
    Side,
    SyncConflict,
)
from supportapp.modules.integrations.run import LONG_CALL_SECONDS, Plan, Steps, call
from supportapp.modules.integrations.texts import outgoing_body
from supportapp.modules.integrations.values import (
    ASSIGNEE,
    MISSING,
    REQUESTER,
    Action,
    CannotTranslateError,
    Rule,
    Value,
    decide,
    equivalent,
    essence,
    normalise,
    same,
    to_local,
    to_remote,
)
from supportapp.modules.tickets.access import load_ticket
from supportapp.modules.tickets.models import Ticket
from supportapp.modules.tickets.service import publish_change
from supportapp_connectors import RemotePerson, RemoteRejected, RemoteTicket

type Problems = dict[str, dict[str, Any]]


class Fields:
    def __init__(self, steps: Steps) -> None:
        self.steps = steps

    async def find_people(self, ticket_id: UUID, *, is_new: bool = False) -> None:
        """Search there for those whom we may have to name, as long as no transaction is open."""
        async with transaction() as session:
            ticket = await load_ticket(session, ticket_id)
            assert ticket is not None  # noqa: S101 - tickets are never deleted
            base = await session.scalar(
                select(ExternalLink.bases).where(ExternalLink.id == self.steps.run.link_id)
            )
            rules, _, people = await self.steps.context(session, ticket)
        outgoing = {rule.field for rule in rules if rule.outgoing}
        wanted: list[User] = []
        if ASSIGNEE in outgoing and ticket.assignee:
            before = (base or {}).get(ASSIGNEE, {}).get("local", MISSING)
            if not same(before, str(ticket.assignee.id)):
                wanted.append(ticket.assignee)
        if is_new and REQUESTER in outgoing and not ticket.requester.is_system:
            wanted.append(ticket.requester)
        for user in wanted:
            if str(user.id) in people.remote_ids:
                continue
            person = await call(self.steps.connector.find_person(user.email))
            self.steps.looked_up.add(str(user.id))
            if person is not None:
                # Many systems find people by an address that they do not show.
                known = RemotePerson(person.id, person.name, person.email or user.email)
                async with transaction() as session:
                    await remember_people(session, self.steps.connection.id, [known])

    def to_local(self, rule: Rule, there: Value, people: People, desk: Desk) -> Value:
        find = people.find_assignee if rule.field == ASSIGNEE else people.find_user
        value = to_local(rule, there, find)
        desk.check(rule, value)
        return value

    def to_remote(self, rule: Rule, local: Value, there: Value, people: People) -> Value:
        try:
            value = to_remote(rule, local, there, people.remote_ids.get)
        except CannotTranslateError:
            if rule.field == ASSIGNEE and str(local) not in self.steps.looked_up:
                self.steps.again = True  # Assigned a moment ago, so nobody has searched yet.
            raise
        return outgoing_body(value) if isinstance(value, str) and rule.is_text else value

    async def compare(
        self,
        session: AsyncSession,
        link: ExternalLink,
        ticket: Ticket,
        actor: User,
        remote: RemoteTicket,
        rules: list[Rule],
        desk: Desk,
        people: People,
        plan: Plan,
    ) -> None:
        """Changes the ticket here at once, and plans what to write there."""
        bases = dict(link.bases)
        problems: Problems = {}
        pulled: dict[str, Value] = {}
        there_by_field: dict[str, Value] = {}
        found = await session.scalars(
            select(SyncConflict).where(SyncConflict.external_link_id == link.id)
        )
        conflicts = {row.local_field: row for row in found}
        for rule in rules:
            if rule.field == REQUESTER:
                continue  # Only for creating tickets.
            if rule.remote_field not in remote.fields:
                problems[rule.field] = {"text": f"{rule.label}: the field no longer exists there"}
                continue
            local = local_value(ticket, rule)
            there = normalise(rule, remote.fields[rule.remote_field])
            there_by_field[rule.field] = there
            base = bases.get(rule.field, {})
            sent = link.sending.get(rule.field)
            if (
                sent is not None
                and not same(base.get("remote", MISSING), there)
                and equivalent(rule, sent["remote"], there)
            ):
                # It was written, but we were interrupted before we could remember that.
                base = bases[rule.field] = {"local": sent["local"], "remote": there}

            as_local: Value = None
            as_remote: Value = None
            pull_error = push_error = None
            try:
                as_local = self.to_local(rule, there, people, desk)
            except CannotTranslateError as error:
                pull_error = str(error)
            local_changed = not same(base.get("local", MISSING), local)
            if rule.outgoing and local_changed:
                try:
                    as_remote = self.to_remote(rule, local, there, people)
                except CannotTranslateError as error:
                    push_error = str(error)
            agree = (pull_error is None and same(as_local, local)) or (
                rule.outgoing and local_changed and push_error is None and same(as_remote, there)
            )
            if not base and rule.is_text and local is not None and there is not None:
                agree = agree or essence(str(local)) == essence(str(there))
            newer = False
            if rule.conflict is ConflictRule.NEWEST and local_changed:
                newer = await last_changed(session, ticket, rule) > remote.updated_at
            conflict = conflicts.get(rule.field)
            action = decide(
                rule,
                base,
                local,
                there,
                agree=agree,
                local_is_newer=newer,
                choice=_valid_choice(conflict, local, there),
            )
            if action is Action.ASK:
                await self._ask(session, link, ticket, rule, desk, conflict, local, there, remote)
                conflicts.pop(rule.field, None)
            elif action is Action.AGREE:
                bases[rule.field] = {"local": local, "remote": there}
            elif action is Action.PULL:
                if pull_error is None:
                    pulled[rule.field] = as_local
                else:
                    problems[rule.field] = {"text": f"{rule.label}: {pull_error}"}
            elif action is Action.PUSH:
                # The decision must survive until it has been carried out.
                conflicts.pop(rule.field, None)
                before = link.problems.get(rule.field, {})
                if push_error is not None:
                    problems[rule.field] = {"text": f"{rule.label}: {push_error}"}
                elif same(before.get("local", MISSING), local) and same(
                    before.get("there", MISSING), there
                ):
                    problems[rule.field] = before  # It was refused, and would be again.
                else:
                    plan.fields[rule.field] = {"local": local, "remote": as_remote, "there": there}
        for conflict in conflicts.values():
            await session.delete(conflict)

        if pulled:
            await change_ticket(session, actor, ticket, pulled)
            names = []
            for rule in rules:
                if rule.field in pulled:
                    there = there_by_field[rule.field]
                    bases[rule.field] = {"local": local_value(ticket, rule), "remote": there}
                    names.append(rule.label)
            self.steps.log(session, link, f"Changed here: {', '.join(names)}", ticket)
        link.bases = bases
        await self._set_problems(session, link, ticket, problems)

    async def _set_problems(
        self, session: AsyncSession, link: ExternalLink, ticket: Ticket, problems: Problems
    ) -> None:
        if problems == link.problems:
            return
        for name, problem in problems.items():
            if link.problems.get(name, {}).get("text") != problem["text"]:
                self.steps.log(session, link, problem["text"], ticket, LogLevel.WARNING)
        link.problems = problems
        await publish_change(session, ticket)

    async def _ask(
        self,
        session: AsyncSession,
        link: ExternalLink,
        ticket: Ticket,
        rule: Rule,
        desk: Desk,
        conflict: SyncConflict | None,
        local: Value,
        there: Value,
        remote: RemoteTicket,
    ) -> None:
        if conflict is None:
            conflict = SyncConflict(
                external_link_id=link.id, local_field=rule.field, created_at=clock.now()
            )
            session.add(conflict)
            message = f"{rule.label} was changed on both sides, and somebody has to decide"
            self.steps.log(session, link, message, ticket, LogLevel.WARNING)
        elif same(conflict.local_value, local) and same(conflict.remote_value, there):
            return
        text = "" if there is None else str(there)
        if text in remote.people:
            text = remote.people[text].name
        conflict.label = rule.label
        conflict.local_value = local
        conflict.remote_value = there
        conflict.local_text = describe_value(ticket, desk, rule, local)
        conflict.remote_text = rule.choice_names.get(text, text)
        conflict.choice = None
        conflict.revision = (conflict.revision or 0) + 1
        await publish_change(session, ticket)

    # Writing there

    async def write(self, plan: Plan) -> None:
        if not plan.fields:
            return
        async with self.steps.ticket_step() as (session, _, ticket):
            rules, _, _ = await self.steps.context(session, ticket)
        todo = [rule for rule in rules if rule.field in plan.fields]
        try:
            await self._write(todo, plan)
        except RemoteRejected as error:
            if len(todo) == 1:
                await self._refused(todo[0], plan, error)
                return
            # One of them is the reason. The others must not suffer from it.
            for rule in todo:
                try:
                    async with self.steps.link_step():
                        pass  # Only to stop if somebody wants that.
                    await self._write([rule], plan)
                except RemoteRejected as single:
                    await self._refused(rule, plan, single)

    async def _write(self, rules: list[Rule], plan: Plan) -> None:
        if not rules:
            return
        remote = await call(
            self.steps.connector.update_ticket(
                self.steps.remote_id,
                {rule.remote_field: plan.fields[rule.field]["remote"] for rule in rules},
            ),
            LONG_CALL_SECONDS,
        )
        async with self.steps.ticket_step() as (session, link, ticket):
            bases, sending, problems = dict(link.bases), dict(link.sending), dict(link.problems)
            for rule in rules:
                there = normalise(rule, remote.fields.get(rule.remote_field))
                sent = plan.fields[rule.field]
                bases[rule.field] = {"local": sent["local"], "remote": there}
                sending.pop(rule.field, None)
                if not rule.is_text and not equivalent(rule, sent["remote"], there):
                    text = f"{rule.label}: the other system ignored the change"
                    problems[rule.field] = {"text": text}
            link.bases, link.sending = bases, sending
            await session.execute(
                delete(SyncConflict).where(
                    SyncConflict.external_link_id == link.id,
                    SyncConflict.local_field.in_([rule.field for rule in rules]),
                )
            )
            names = ", ".join(rule.label for rule in rules)
            self.steps.log(session, link, f"Changed there: {names}", ticket)
            await self._set_problems(session, link, ticket, problems)

    async def _refused(self, rule: Rule, plan: Plan, error: RemoteRejected) -> None:
        sent = plan.fields[rule.field]
        async with self.steps.ticket_step() as (session, link, ticket):
            sending = dict(link.sending)
            sending.pop(rule.field, None)
            link.sending = sending
            problem = {
                "text": f"{rule.label}: {error}",
                "local": sent["local"],
                "there": sent["there"],
            }
            await self._set_problems(session, link, ticket, {**link.problems, rule.field: problem})


def _valid_choice(conflict: SyncConflict | None, local: Value, there: Value) -> Side | None:
    """What a person has decided. Counts only if the value that gives way is still the one that the
    person saw."""
    if conflict is None or conflict.choice is None:
        return None
    if conflict.choice is Side.LOCAL:
        return Side.LOCAL if same(conflict.remote_value, there) else None
    return Side.REMOTE if same(conflict.local_value, local) else None
