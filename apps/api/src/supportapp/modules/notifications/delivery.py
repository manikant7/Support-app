"""Decides who hears of something. Runs in jobs, and asks what people can see at that moment."""

import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, NotRequired, TypedDict
from uuid import UUID, uuid7

from sqlalchemy import ARRAY, Row, Uuid, case, cast, exists, func, or_, select, union
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from supportapp.core.config import get_settings
from supportapp.core.events import publish_to
from supportapp.modules.email import outbox
from supportapp.modules.identity.models import User, team_member
from supportapp.modules.notifications.models import (
    Follower,
    Notification,
    NotificationKind,
    NotificationSettings,
)
from supportapp.modules.notifications.service import channels_for
from supportapp.modules.projects.access import works_in
from supportapp.modules.tickets.access import (
    load_person,
    load_ticket,
    readers,
    ticket_relations,
)
from supportapp.modules.tickets.mentions import mentioned_ids, plain_mentions
from supportapp.modules.tickets.models import Comment, SlaTimer, Ticket, Visibility

DUE_SOON = timedelta(minutes=30)
REPORT_BREACHES_FOR = timedelta(hours=2)
"""How long after a breach someone can still hear of it: an assignee who is new, or everyone if the
worker did not run. Keeps the search short."""
WARNINGS_AT_ONCE = 200


class Event(TypedDict):
    """What happened to a ticket. IDs, as text because jobs are stored as JSON."""

    actor: str
    comment: NotRequired[str]
    assignee: NotRequired[str]
    """Who has just been assigned."""
    team: NotRequired[str]


async def _insert(session: AsyncSession, rows: list[dict[str, Any]]) -> set[UUID]:
    """Returns the IDs of the new ones, and tells their readers. The others existed already."""
    if not rows:
        return set()
    added = (
        await session.execute(
            insert(Notification)
            .values(rows)
            .on_conflict_do_nothing()
            .returning(Notification.id, Notification.user_id, Notification.in_app)
        )
    ).all()
    await publish_to(session, "notification", {row.user_id for row in added if row.in_app})
    return {row.id for row in added}


async def _recipients(
    session: AsyncSession, ticket: Ticket, source_id: UUID, people: set[UUID], team_id: UUID | None
) -> Sequence[Row[User, dict[str, dict[str, bool]] | None, bool, bool]]:
    """These people, the followers, and the members of the team, as far as they can see the ticket
    and have not been told already. With their settings, and whether they follow and are in the
    team."""
    listed = func.unnest(cast(list(people), ARRAY(Uuid))).column_valued("person")
    ids = [
        select(listed),
        select(Follower.user_id).where(Follower.ticket_id == ticket.id),
    ]
    if team_id is not None:
        ids.append(select(team_member.c.user_id).where(team_member.c.team_id == team_id))
    in_team = exists().where(team_member.c.team_id == team_id, team_member.c.user_id == User.id)
    follows = exists().where(Follower.ticket_id == ticket.id, Follower.user_id == User.id)
    result = await session.execute(
        select(User, NotificationSettings.channels, follows, in_team)
        .outerjoin(NotificationSettings, NotificationSettings.user_id == User.id)
        .where(
            User.id.in_(union(*ids)),
            or_(*readers(ticket, Visibility.PUBLIC)),
            ~exists().where(Notification.user_id == User.id, Notification.source_id == source_id),
        )
        .options(lazyload(User.customer_org))
    )
    return result.all()


async def deliver(
    session: AsyncSession, ticket_id: UUID, source_id: UUID, events: list[Event]
) -> None:
    """The number of queries does not depend on how many people are told. Doing it again changes
    nothing."""
    ticket = await load_ticket(session, ticket_id)
    if ticket is None:
        return
    comment_ids = [UUID(event["comment"]) for event in events if "comment" in event]
    comments: dict[UUID, Comment] = {}
    if comment_ids:
        statement = select(Comment).where(Comment.id.in_(comment_ids))
        found = await session.scalars(statement.options(load_person(Comment.author)))
        comments = {comment.id: comment for comment in found}
    mentioned = {comment.id: mentioned_ids(comment.body) for comment in comments.values()}

    people = set().union(*mentioned.values())
    if ticket.assignee_id is not None:
        people.add(ticket.assignee_id)
    # It may belong to another team by now.
    team = str(ticket.team_id)
    team_id = ticket.team_id if any(event.get("team") == team for event in events) else None
    recipients = await _recipients(session, ticket, source_id, people, team_id)

    now = datetime.now(UTC)
    rows: list[dict[str, Any]] = []
    emails: list[tuple[UUID, User, NotificationKind, Event]] = []
    for user, settings, follows, in_team in recipients:
        is_staff = user.role.is_staff
        reasons: list[tuple[NotificationKind, Event]] = []
        for event in events:
            if event["actor"] == str(user.id):
                continue
            comment = comments.get(UUID(event["comment"])) if "comment" in event else None
            if comment and (is_staff or comment.visibility is Visibility.PUBLIC):
                if user.id in mentioned[comment.id]:
                    reasons.append((NotificationKind.MENTIONED, event))
                if follows or user.id == ticket.assignee_id:
                    reasons.append((NotificationKind.COMMENTED, event))
            if user.id == ticket.assignee_id and event.get("assignee") == str(user.id):
                reasons.append((NotificationKind.ASSIGNED, event))
            if in_team and event.get("team") == team:
                reasons.append((NotificationKind.TEAM_ASSIGNED, event))

        channels = channels_for(user, settings)
        ranks = list(channels)
        reasons = sorted((r for r in reasons if r[0] in channels), key=lambda r: ranks.index(r[0]))
        in_app = next((reason for reason in reasons if channels[reason[0]].in_app), None)
        by_email = next((reason for reason in reasons if channels[reason[0]].email), None)
        if by_email and not is_staff and user.id == ticket.requester_id:
            by_email = None  # Requesters get every public reply by email anyway.
        if not (chosen := in_app or by_email):
            continue
        kind, event = chosen
        notification_id = uuid7()
        rows.append(
            {
                "id": notification_id,
                "user_id": user.id,
                "source_id": source_id,
                "kind": kind,
                "ticket_id": ticket.id,
                "comment_id": UUID(event["comment"]) if "comment" in event else None,
                "actor_id": UUID(event["actor"]),
                "in_app": in_app is not None,
                "created_at": now,
                "read_at": None if in_app else now,
            }
        )
        if by_email:
            emails.append((notification_id, user, *by_email))

    added = await _insert(session, rows)
    emails = [email for email in emails if email[0] in added]
    if not emails:
        return
    actor_ids = {UUID(event["actor"]) for *_, event in emails}
    found_names = await session.execute(select(User.id, User.name).where(User.id.in_(actor_ids)))
    names = {row.id: row.name for row in found_names}
    for _, user, kind, event in emails:
        comment = comments.get(UUID(event["comment"])) if "comment" in event else None
        actor = (comment and comment.author_name) or names[UUID(event["actor"])]
        await _send_email(session, user, ticket, kind, actor, comment)


# Service levels


async def warn_about_due_times(session: AsyncSession) -> int:
    """Tells assignees of timers that are due soon or have just been breached, each once. Returns
    how many there were, at most WARNINGS_AT_ONCE."""
    now = datetime.now(UTC)
    kind = case(
        (SlaTimer.due_at <= now, NotificationKind.SLA_BREACHED.value),
        else_=NotificationKind.SLA_DUE_SOON.value,
    )
    found = (
        await session.execute(
            select(SlaTimer.id, kind.label("kind"), Ticket, NotificationSettings.channels)
            .join(Ticket, Ticket.id == SlaTimer.ticket_id)
            .join(User, User.id == Ticket.assignee_id)
            .outerjoin(NotificationSettings, NotificationSettings.user_id == User.id)
            .where(
                SlaTimer.due_at > now - REPORT_BREACHES_FOR,
                SlaTimer.due_at <= now + DUE_SOON,
                User.is_active,
                works_in(Ticket.project_id),
                ~exists().where(
                    Notification.user_id == Ticket.assignee_id,
                    Notification.source_id == SlaTimer.id,
                    Notification.kind == kind,
                ),
            )
            .order_by(kind, SlaTimer.due_at)
            .limit(WARNINGS_AT_ONCE)
            .options(*ticket_relations())
        )
    ).all()

    rows: list[dict[str, Any]] = []
    emails: list[tuple[UUID, User, Ticket, NotificationKind]] = []
    told: set[UUID] = set()
    for timer_id, value, ticket, settings in found:
        assignee = ticket.assignee
        channels = channels_for(assignee, settings)[NotificationKind(value)]
        # Both timers of a ticket can be due at once. The second is only recorded, like one that
        # the assignee does not want to hear of, so that it is not found again.
        is_first = ticket.id not in told
        told.add(ticket.id)
        in_app = is_first and channels.in_app
        notification_id = uuid7()
        rows.append(
            {
                "id": notification_id,
                "user_id": assignee.id,
                "source_id": timer_id,
                "kind": channels.kind,
                "ticket_id": ticket.id,
                "comment_id": None,
                "actor_id": None,
                "in_app": in_app,
                "created_at": now,
                "read_at": None if in_app else now,
            }
        )
        if is_first and channels.email:
            emails.append((notification_id, assignee, ticket, channels.kind))
    added = await _insert(session, rows)
    for notification_id, assignee, ticket, channel in emails:
        if notification_id in added:
            await _send_email(session, assignee, ticket, channel, "", None)
    return len(found)


# Email

_SENTENCES = {
    NotificationKind.MENTIONED: "{actor} mentioned you",
    NotificationKind.ASSIGNED: "{actor} assigned this ticket to you",
    NotificationKind.COMMENTED: "{actor} wrote a comment",
    NotificationKind.TEAM_ASSIGNED: "{actor} assigned this ticket to your team",
    NotificationKind.SLA_BREACHED: "This ticket is overdue",
    NotificationKind.SLA_DUE_SOON: "This ticket is due soon",
}


def _escape(text: str) -> str:
    """Show a name or title in Markdown as it is."""
    return re.sub(r"([\\`*_\[\]<>&~|!#])", r"\\\1", text)


async def _send_email(
    session: AsyncSession,
    user: User,
    ticket: Ticket,
    kind: NotificationKind,
    actor: str,
    comment: Comment | None,
) -> None:
    area = "agent/tickets" if user.role.is_staff else "portal/requests"
    url = f"{get_settings().public_url}/{area}/{ticket.key}"
    if comment:
        url += f"#comment-{comment.id}"
    parts = [
        f"{_escape(_SENTENCES[kind].format(actor=actor))}: **{_escape(ticket.title)}**",
        f"[{ticket.key}]({url})",
    ]
    if comment:
        parts.insert(1, plain_mentions(comment.body))
    subject = f"{_SENTENCES[kind].format(actor=actor)}: {ticket.title} ({ticket.key})"
    await outbox.queue_email(session, user, subject, "\n\n".join(parts), ticket=ticket)
