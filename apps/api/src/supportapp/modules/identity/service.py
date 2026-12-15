from uuid import UUID, uuid7

from fastapi import HTTPException, status
from sqlalchemy import delete, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from supportapp.core.db import conflict_if_duplicate, contains
from supportapp.modules.identity import auth
from supportapp.modules.identity.models import (
    STAFF_ROLES,
    CustomerOrg,
    Role,
    Team,
    User,
    team_member,
)
from supportapp.modules.identity.schemas import TeamUpdate, UserCreate, UserUpdate

EMAIL_TAKEN = "another user has this email address"
NAME_TAKEN = "this name is already in use"


async def get_user(session: AsyncSession, user_id: UUID) -> User:
    user = await session.get(User, user_id)
    if user is None or user.is_system:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such user")
    return user


async def system_user(session: AsyncSession, login: str, name: str) -> User:
    """The account that stands for a part of this application, which is created if necessary.
    It is like an administrator who cannot sign in."""
    email = f"{login}@system.invalid"
    await session.execute(
        insert(User)
        .values(
            id=uuid7(), email=email, name=name, role=Role.ADMIN, is_active=False, is_system=True
        )
        .on_conflict_do_nothing(index_elements=[User.email])
    )
    user = await session.scalar(select(User).where(User.email == email))
    assert user is not None and user.is_system  # noqa: S101 - `Email` refuses this domain.
    return user


async def list_users(
    session: AsyncSession, *, staff: bool | None, active: bool | None, q: str, limit: int
) -> list[User]:
    statement = select(User).where(~User.is_system).order_by(User.name, User.id).limit(limit)
    if staff is not None:
        statement = statement.where(
            User.role.in_(STAFF_ROLES) if staff else User.role == Role.CUSTOMER
        )
    if active is not None:
        statement = statement.where(User.is_active == active)
    if q:
        statement = statement.where(
            or_(User.name.ilike(contains(q)), User.email.ilike(contains(q)))
        )
    return list(await session.scalars(statement))


async def _resolve_org(
    session: AsyncSession, role: Role, org_id: UUID | None
) -> CustomerOrg | None:
    if org_id is None:
        return None
    if role.is_staff:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "only customers belong to a customer organisation",
        )
    return await get_org(session, org_id)


async def create_user(session: AsyncSession, data: UserCreate) -> User:
    org = await _resolve_org(session, data.role, data.customer_org_id)
    user = User(email=data.email, name=data.name, role=data.role, is_active=True, customer_org=org)
    async with conflict_if_duplicate(session, EMAIL_TAKEN):
        session.add(user)
    return user


async def update_user(session: AsyncSession, user: User, data: UserUpdate) -> None:
    changes = data.model_dump(exclude_unset=True)
    role = changes.get("role", user.role)
    if role.is_staff and not user.role.is_staff:
        changes.setdefault("customer_org_id", None)
    if not role.is_staff and user.role.is_staff:
        await session.execute(delete(team_member).where(team_member.c.user_id == user.id))
    if "customer_org_id" in changes:
        user.customer_org = await _resolve_org(session, role, changes.pop("customer_org_id"))
    async with conflict_if_duplicate(session, EMAIL_TAKEN):
        for field, value in changes.items():
            setattr(user, field, value)
    if not user.is_active:
        await auth.end_all_sessions(session, user.id)


async def get_org(session: AsyncSession, org_id: UUID) -> CustomerOrg:
    org = await session.get(CustomerOrg, org_id)
    if org is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such customer organisation")
    return org


async def list_orgs(session: AsyncSession) -> list[CustomerOrg]:
    return list(await session.scalars(select(CustomerOrg).order_by(CustomerOrg.name)))


async def create_org(session: AsyncSession, name: str) -> CustomerOrg:
    org = CustomerOrg(name=name)
    async with conflict_if_duplicate(session, NAME_TAKEN):
        session.add(org)
    return org


async def rename_org(session: AsyncSession, org_id: UUID, name: str) -> CustomerOrg:
    org = await get_org(session, org_id)
    async with conflict_if_duplicate(session, NAME_TAKEN):
        org.name = name
    return org


async def list_teams(session: AsyncSession) -> list[Team]:
    statement = select(Team).order_by(Team.name).options(selectinload(Team.members))
    return list(await session.scalars(statement))


async def create_team(session: AsyncSession, name: str) -> Team:
    team = Team(name=name, members=[])
    async with conflict_if_duplicate(session, NAME_TAKEN):
        session.add(team)
    return team


async def update_team(session: AsyncSession, team_id: UUID, data: TeamUpdate) -> Team:
    team = await session.get(Team, team_id, options=[selectinload(Team.members)])
    if team is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such team")
    if "member_ids" in data.model_fields_set:
        wanted = set(data.member_ids)
        members = await session.scalars(
            select(User).where(User.id.in_(wanted), User.role.in_(STAFF_ROLES)).order_by(User.name)
        )
        team.members = list(members)
        if len(team.members) != len(wanted):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "team members must be staff users"
            )
    if "name" in data.model_fields_set:
        async with conflict_if_duplicate(session, NAME_TAKEN):
            team.name = data.name
    return team
