from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from supportapp.core.types import Name, RequiredLongText
from supportapp.modules.identity.schemas import FromModel, Ref
from supportapp.modules.kb.models import Audience
from supportapp.modules.projects.schemas import ProjectKey


class ArticleSummary(BaseModel):
    id: UUID
    project: str | None
    title: str
    audience: Audience
    updated_at: datetime


class ArticleOut(ArticleSummary):
    body: str
    version: int


class ArticleIn(BaseModel):
    title: Name
    body: RequiredLongText
    audience: Audience
    project: ProjectKey | None
    """Limits the article to people who can see this project."""


class ArticleUpdate(ArticleIn):
    version: int
    """The version you are editing. If it is no longer current, the edit is refused."""


class RevisionOut(FromModel):
    version: int
    title: str
    body: str
    audience: Audience
    author: Ref
    created_at: datetime
