from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.modules.notifications.delivery import Event
from supportapp.modules.notifications.service import follow
from supportapp.modules.notifications.tasks import queue_notifications
from supportapp.modules.tickets.activity import Activity, ActivityKind, subscribe
from supportapp.modules.tickets.mentions import mentioned_ids
from supportapp.modules.tickets.models import Comment, HistoryEntry


def _new_value(entry: HistoryEntry, field: str) -> str | None:
    return next(
        (change.get("new_id") for change in entry.changes if change["field"] == field), None
    )


@subscribe
async def notify(session: AsyncSession, activity: Activity) -> None:
    """Whom to tell is decided later, by a job. Only following begins at once, because people see
    that on the ticket."""
    ticket, entry = activity.ticket, activity.entry
    event: Event = {"actor": str(activity.actor.id)}
    followers: set[UUID] = set()
    if isinstance(entry, Comment):
        event["comment"] = str(entry.id)
        followers = mentioned_ids(entry.body)
        if activity.actor.role.is_staff:
            followers.add(activity.actor.id)
    elif isinstance(entry, HistoryEntry):
        if activity.kind is ActivityKind.CREATED:
            assignee = str(ticket.assignee.id) if ticket.assignee else None
            team = str(ticket.team.id) if ticket.team else None
        else:
            assignee, team = _new_value(entry, "assignee"), _new_value(entry, "team")
        if assignee:
            event["assignee"] = assignee
            followers = {UUID(assignee)}
        if team:
            event["team"] = team
    if len(event) == 1:
        return  # Nobody needs to know.
    if followers:
        await follow(session, ticket, followers)
    await queue_notifications(session, ticket, event)
