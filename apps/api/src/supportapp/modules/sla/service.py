from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from supportapp.core.db import conflict_if_duplicate, conflict_if_in_use
from supportapp.core.jobs import enqueue
from supportapp.modules.identity.models import CustomerOrg
from supportapp.modules.projects.models import Project
from supportapp.modules.sla.models import BusinessCalendar, SlaPolicy
from supportapp.modules.sla.schemas import CalendarIn, SlaPolicyIn


async def list_calendars(session: AsyncSession) -> list[BusinessCalendar]:
    return list(await session.scalars(select(BusinessCalendar).order_by(BusinessCalendar.name)))


async def _get_calendar(session: AsyncSession, calendar_id: UUID) -> BusinessCalendar:
    calendar = await session.get(BusinessCalendar, calendar_id)
    if calendar is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such calendar")
    return calendar


async def save_calendar(
    session: AsyncSession, data: CalendarIn, calendar_id: UUID | None = None
) -> BusinessCalendar:
    """Add a calendar, or replace one. Due times that depend on it follow within moments."""
    values = data.model_dump(mode="json")
    values["holidays"] = sorted(set(values["holidays"]))
    calendar = (
        BusinessCalendar() if calendar_id is None else await _get_calendar(session, calendar_id)
    )
    async with conflict_if_duplicate(session, "another calendar has this name"):
        for field, value in values.items():
            setattr(calendar, field, value)
        session.add(calendar)
    if calendar_id is not None:
        await enqueue(
            session,
            "tickets.recalculate_due_times",
            lock=f"calendar-{calendar.id}",
            calendar_id=str(calendar.id),
        )
    return calendar


async def delete_calendar(session: AsyncSession, calendar_id: UUID) -> None:
    calendar = await _get_calendar(session, calendar_id)
    async with conflict_if_in_use(session, "service levels or tickets use this calendar"):
        await session.delete(calendar)


async def list_policies(session: AsyncSession, project: Project) -> list[SlaPolicy]:
    """The one for everyone else comes first."""
    statement = (
        select(SlaPolicy)
        .outerjoin(SlaPolicy.customer_org)
        .where(SlaPolicy.project_id == project.id)
        .order_by(CustomerOrg.name.nulls_first())
        .options(joinedload(SlaPolicy.customer_org), joinedload(SlaPolicy.calendar))
        # The policies may just have been changed.
        .execution_options(populate_existing=True)
    )
    return list(await session.scalars(statement))


async def replace_policies(
    session: AsyncSession, project: Project, policies: list[SlaPolicyIn]
) -> None:
    """`project` must have been read with a lock."""
    for item in policies:
        await _get_calendar(session, item.calendar_id)
        if item.customer_org_id and not await session.get(CustomerOrg, item.customer_org_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such customer organisation")
    existing = await session.scalars(select(SlaPolicy).where(SlaPolicy.project_id == project.id))
    by_org = {policy.customer_org_id: policy for policy in existing}
    for item in policies:
        policy = by_org.pop(item.customer_org_id, None) or SlaPolicy(
            project_id=project.id, customer_org_id=item.customer_org_id
        )
        policy.calendar_id = item.calendar_id
        policy.targets = {
            priority.value: targets.model_dump() for priority, targets in item.targets.items()
        }
        session.add(policy)
    for unwanted in by_org.values():
        await session.delete(unwanted)
    await session.flush()


async def find_policy(
    session: AsyncSession, project_id: UUID, customer_org_id: UUID | None
) -> SlaPolicy | None:
    """The customer's own policy if there is one, or the general one."""
    return (
        await session.scalars(
            select(SlaPolicy)
            .where(
                SlaPolicy.project_id == project_id,
                or_(
                    SlaPolicy.customer_org_id == customer_org_id,
                    SlaPolicy.customer_org_id.is_(None),
                ),
            )
            .order_by(SlaPolicy.customer_org_id.nulls_last())
            .limit(1)
            .options(joinedload(SlaPolicy.calendar))
        )
    ).first()
