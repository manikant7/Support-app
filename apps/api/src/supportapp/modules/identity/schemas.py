from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

from supportapp.core.types import Name
from supportapp.modules.identity.models import Role


def _not_system(email: str) -> str:
    if email.endswith("@system.invalid"):
        raise ValueError("this domain is reserved")
    return email


# Deliberately loose: the only real test of an address is sending to it.
Email = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=320, pattern=r"^[^@\s\x00]+@[^@\s\x00]+$"),
    AfterValidator(str.lower),
    AfterValidator(_not_system),
]
NewPassword = Annotated[str, StringConstraints(min_length=12, max_length=200)]
# Bounded, because hashing very long input is expensive.
Password = Annotated[str, StringConstraints(max_length=200)]


class FromModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Ref(FromModel):
    """A user, team or organisation, as shown inside something else."""

    id: UUID
    name: str


class UserOut(FromModel):
    id: UUID
    email: str
    name: str
    role: Role
    is_active: bool
    customer_org: Ref | None
    all_projects: bool
    """Whether this staff member works in every project."""


class UserCreate(BaseModel):
    email: Email
    name: Name
    role: Role
    customer_org_id: UUID | None = None


class UserUpdate(BaseModel):
    """Only the fields that are sent are changed. The defaults are never used."""

    email: Email = ""
    name: Name = ""
    role: Role = Role.CUSTOMER
    is_active: bool = True
    customer_org_id: UUID | None = None


class NameIn(BaseModel):
    name: Name


class TeamOut(Ref):
    members: list[Ref]


class TeamUpdate(BaseModel):
    """Only the fields that are sent are changed. The defaults are never used."""

    name: Name = ""
    member_ids: list[UUID] = []


class PasswordLinkOut(BaseModel):
    url: str
    expires_at: datetime


class LoginIn(BaseModel):
    email: Email
    password: Password


class PasswordChange(BaseModel):
    current_password: Password
    new_password: NewPassword


class PasswordFromLink(BaseModel):
    token: Annotated[str, StringConstraints(max_length=200)]
    new_password: NewPassword


class SignInOptions(BaseModel):
    oidc_name: str | None
