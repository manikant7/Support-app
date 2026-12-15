from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, Field, JsonValue

from supportapp.core.types import LongText, Name, ShortText
from supportapp.modules.projects.models import Priority
from supportapp.modules.projects.schemas import CustomFieldOut


class CatalogItemIn(BaseModel):
    name: Name
    category: ShortText = ""
    summary: ShortText = ""
    instructions: LongText = ""
    field_ids: Annotated[list[UUID], Field(max_length=50)] = []
    """Custom fields to ask for, in order. Customers can fill them in even if they are otherwise
    not open to customers, but do not see them afterwards."""
    type_id: UUID
    priority: Priority = Priority.NORMAL
    team_id: UUID | None = None
    is_active: bool = True


class CatalogItemAdmin(CatalogItemIn):
    id: UUID


class CatalogItemOut(BaseModel):
    id: UUID
    project: str
    name: str
    category: str
    summary: str
    instructions: str
    fields: list[CustomFieldOut]


class RequestIn(BaseModel):
    title: Name
    description: LongText = ""
    custom_fields: dict[UUID, JsonValue] = {}


class RequestOut(BaseModel):
    key: str
