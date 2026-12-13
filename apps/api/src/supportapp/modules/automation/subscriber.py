from datetime import UTC, datetime

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.modules.automation.matching import changed_names
from supportapp.modules.automation.models import Rule
from supportapp.modules.automation.runner import queue_run
from supportapp.modules.automation.schemas import TriggerKind
from supportapp.modules.tickets.activity import BY_AUTOMATION, Activity, ActivityKind, subscribe
from supportapp.modules.tickets.models import Comment, HistoryEntry, Visibility


def _comment_kind(activity: Activity, comment: Comment) -> TriggerKind:
    if comment.visibility is Visibility.INTERNAL:
        return TriggerKind.NOTE
    author = activity.author
    # Staff can be customers too, of another team.
    is_customer = (
        not activity.answers
        or not author.role.is_staff
        or author.id == activity.ticket.requester_id
    )
    return TriggerKind.CUSTOMER_REPLY if is_customer else TriggerKind.STAFF_REPLY


@subscribe
async def queue_rules(session: AsyncSession, activity: Activity) -> None:
    """Only if the project has a rule for this. What automation does sets off no rules, so they can
    never run in circles."""
    if activity.is_import or activity.origin == BY_AUTOMATION:
        return
    if activity.kind is ActivityKind.ATTACHED:
        return
    entry = activity.entry
    changed_fields: list[str] = []
    if isinstance(entry, Comment):
        kind = _comment_kind(activity, entry)
        names = [kind.value]
    elif activity.kind is ActivityKind.CREATED:
        kind = TriggerKind.CREATED
        names = [kind.value]
    else:
        assert isinstance(entry, HistoryEntry)  # noqa: S101 - files are excluded above
        kind = TriggerKind.CHANGED
        changed_fields = [str(change["field"]) for change in entry.changes]
        names = changed_names(changed_fields)
    ticket = activity.ticket
    has_rule = exists().where(
        Rule.project_id == ticket.project_id, Rule.is_enabled, Rule.events.overlap(names)
    )
    if await session.scalar(select(has_rule)):
        await queue_run(
            session,
            ticket.id,
            kind,
            datetime.now(UTC),
            origin=activity.origin,
            changed_fields=changed_fields,
        )
