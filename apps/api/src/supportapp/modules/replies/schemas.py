from typing import Annotated, Self
from uuid import UUID

from pydantic import AfterValidator, BaseModel, model_validator

from supportapp.core.types import Name, RequiredLongText
from supportapp.modules.projects.schemas import ProjectKey
from supportapp.modules.tickets.templates import check_template

WRITER = "me.name"


class CannedReplyIn(BaseModel):
    title: Name
    body: Annotated[RequiredLongText, AfterValidator(lambda text: check_template(text, WRITER))]
    """Markdown. May contain placeholders, such as {{requester.name}}."""
    is_personal: bool
    """Only for you. Shared ones are managed by managers."""
    project: ProjectKey | None = None
    """Limits a shared one to a project."""

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.is_personal and self.project:
            raise ValueError("a personal reply does not belong to a project")
        return self


class CannedReplyOut(BaseModel):
    id: UUID
    title: str
    body: str
    is_personal: bool
    project: str | None
    can_edit: bool


class RenderedReply(BaseModel):
    """Ready to be sent. `text` has the values of the ticket instead of the placeholders."""

    id: UUID
    title: str
    text: str
    is_personal: bool
