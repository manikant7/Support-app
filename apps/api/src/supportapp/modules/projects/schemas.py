from typing import Annotated

from pydantic import BaseModel, StringConstraints

from supportapp.core.types import LongText, Name
from supportapp.modules.identity.schemas import FromModel

ProjectKey = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z][A-Za-z0-9]{1,9}$"),
]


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
