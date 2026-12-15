from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, model_validator

from supportapp.core.types import LongText, Name, ShortText
from supportapp.modules.identity.schemas import FromModel, Ref
from supportapp.modules.projects.models import FieldType, StatusCategory

ProjectKey = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z][A-Za-z0-9]{1,9}$"),
]
Label = Annotated[Name, StringConstraints(max_length=50)]


def _check_unique(names: list[str]) -> None:
    if len({name.casefold() for name in names}) != len(names):
        raise ValueError("names must be different from each other")


class ProjectOut(FromModel):
    key: str
    name: str
    description: str
    customer_visible: bool
    is_archived: bool


class ProjectCreate(BaseModel):
    key: ProjectKey
    name: Name
    description: LongText = ""
    customer_visible: bool = False


class ProjectUpdate(BaseModel):
    """Only the fields that are sent are changed. The defaults are never used."""

    name: Name = ""
    description: LongText = ""
    customer_visible: bool = False
    is_archived: bool = False


class ProjectAccess(BaseModel):
    """Which projects a staff member works in."""

    all_projects: bool
    """Includes projects added later. If true, `projects` is ignored."""
    projects: list[ProjectKey] = []


class StatusOut(FromModel):
    id: UUID
    name: str
    category: StatusCategory


class WorkflowStatusOut(StatusOut):
    next: list[UUID]


class WorkflowOut(BaseModel):
    restrict_transitions: bool
    statuses: list[WorkflowStatusOut]


class StatusIn(BaseModel):
    id: UUID | None = None
    """Null for a new status."""
    name: Label
    category: StatusCategory
    """Cannot be changed for an existing status."""
    next: list[int] = []
    """Positions in the list of statuses, starting at 0, that tickets can go to from here."""


class WorkflowIn(BaseModel):
    """Replaces the whole workflow. New tickets start in the first NEW status, and go to the
    first OPEN status when a customer replies to a waiting or resolved one."""

    restrict_transitions: bool
    """If false, `next` is ignored."""
    statuses: Annotated[list[StatusIn], Field(max_length=50)]

    @model_validator(mode="after")
    def _check(self) -> Self:
        _check_unique([status.name for status in self.statuses])
        categories = {status.category for status in self.statuses}
        if not {StatusCategory.NEW, StatusCategory.OPEN} <= categories:
            raise ValueError("there must be a status for new and one for open tickets")
        if not any(category.is_done for category in categories):
            raise ValueError("there must be a status for resolved or closed tickets")
        for status in self.statuses:
            if any(not 0 <= index < len(self.statuses) for index in status.next):
                raise ValueError("next refers to a status that is not in the list")
        return self


class TicketTypeIn(BaseModel):
    id: UUID | None = None
    """Null for a new type."""
    name: Label


class TicketTypesIn(BaseModel):
    """Replaces all ticket types. The first one is the default."""

    types: Annotated[list[TicketTypeIn], Field(min_length=1, max_length=50)]

    @model_validator(mode="after")
    def _check(self) -> Self:
        _check_unique([item.name for item in self.types])
        return self


class CustomFieldOut(FromModel):
    id: UUID
    name: str
    hint: str
    type: FieldType
    options: list[str]
    required: bool
    customer_visible: bool


class CustomFieldIn(BaseModel):
    id: UUID | None = None
    """Null for a new field."""
    name: Label
    hint: ShortText = ""
    type: FieldType
    """Cannot be changed for an existing field."""
    options: Annotated[list[Label], Field(max_length=200)] = []
    required: bool = False
    """Whether forms that show this field insist on a value."""
    customer_visible: bool = False

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.type is FieldType.SELECT) != bool(self.options):
            raise ValueError("only a select field has options, and it needs at least one")
        _check_unique(self.options)
        return self


class CustomFieldsIn(BaseModel):
    """Replaces all custom fields. Leaving one out deletes it and hides its values."""

    fields: Annotated[list[CustomFieldIn], Field(max_length=50)]

    @model_validator(mode="after")
    def _check(self) -> Self:
        _check_unique([field.name for field in self.fields])
        return self


class ProjectConfig(BaseModel):
    """What staff need to show and edit tickets."""

    workflow: WorkflowOut
    types: list[Ref]
    fields: list[CustomFieldOut]
    staff: list[Ref]
    """Who tickets can be assigned to."""
