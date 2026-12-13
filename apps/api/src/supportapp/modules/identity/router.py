from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status

from supportapp.core.db import SessionDep
from supportapp.core.types import SearchText
from supportapp.modules.identity import auth, service
from supportapp.modules.identity.access import Admin, Manager, Staff
from supportapp.modules.identity.models import Role
from supportapp.modules.identity.schemas import (
    NameIn,
    PasswordLinkOut,
    Ref,
    TeamOut,
    TeamUpdate,
    UserCreate,
    UserOut,
    UserUpdate,
)

router = APIRouter(tags=["people"])


@router.get("/users")
async def list_users(
    _: Staff,
    session: SessionDep,
    staff: bool | None = None,
    active: bool | None = None,
    q: SearchText = "",
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[UserOut]:
    users = await service.list_users(session, staff=staff, active=active, q=q, limit=limit)
    return [UserOut.model_validate(user) for user in users]


@router.post("/users", status_code=status.HTTP_201_CREATED)
async def create_user(body: UserCreate, actor: Staff, session: SessionDep) -> UserOut:
    """Any staff member can add a customer. Only administrators can add staff."""
    if body.role is not Role.CUSTOMER and actor.role is not Role.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only administrators can add staff")
    return UserOut.model_validate(await service.create_user(session, body))


@router.patch("/users/{user_id}")
async def update_user(
    user_id: UUID, body: UserUpdate, actor: Admin, session: SessionDep
) -> UserOut:
    if user_id == actor.id and {"role", "is_active"} & body.model_fields_set:
        # Guarantees that at least one administrator remains.
        raise HTTPException(
            status.HTTP_409_CONFLICT, "you cannot change your own role or deactivate yourself"
        )
    user = await service.get_user(session, user_id)
    await service.update_user(session, user, body)
    return UserOut.model_validate(user)


@router.post("/users/{user_id}/password-link")
async def create_password_link(user_id: UUID, _: Admin, session: SessionDep) -> PasswordLinkOut:
    user = await service.get_user(session, user_id)
    url, expires_at = await auth.create_password_link(session, user)
    return PasswordLinkOut(url=url, expires_at=expires_at)


@router.get("/customer-orgs")
async def list_customer_orgs(_: Staff, session: SessionDep) -> list[Ref]:
    return [Ref.model_validate(org) for org in await service.list_orgs(session)]


@router.post("/customer-orgs", status_code=status.HTTP_201_CREATED)
async def create_customer_org(body: NameIn, _: Staff, session: SessionDep) -> Ref:
    return Ref.model_validate(await service.create_org(session, body.name))


@router.patch("/customer-orgs/{org_id}")
async def rename_customer_org(org_id: UUID, body: NameIn, _: Manager, session: SessionDep) -> Ref:
    return Ref.model_validate(await service.rename_org(session, org_id, body.name))


@router.get("/teams")
async def list_teams(_: Staff, session: SessionDep) -> list[TeamOut]:
    return [TeamOut.model_validate(team) for team in await service.list_teams(session)]


@router.post("/teams", status_code=status.HTTP_201_CREATED)
async def create_team(body: NameIn, _: Manager, session: SessionDep) -> TeamOut:
    return TeamOut.model_validate(await service.create_team(session, body.name))


@router.patch("/teams/{team_id}")
async def update_team(team_id: UUID, body: TeamUpdate, _: Manager, session: SessionDep) -> TeamOut:
    return TeamOut.model_validate(await service.update_team(session, team_id, body))
