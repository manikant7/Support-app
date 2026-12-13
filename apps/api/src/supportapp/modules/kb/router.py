from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from supportapp.core.db import SessionDep
from supportapp.core.types import SearchText
from supportapp.modules.identity.access import CurrentUser, Staff
from supportapp.modules.kb import service
from supportapp.modules.kb.models import Article, Audience
from supportapp.modules.kb.schemas import (
    ArticleIn,
    ArticleOut,
    ArticleSummary,
    ArticleUpdate,
    RevisionOut,
)

router = APIRouter(prefix="/articles", tags=["knowledge base"])


def _summary(article: Article) -> ArticleSummary:
    return ArticleSummary(
        id=article.id,
        project=article.project.key if article.project else None,
        title=article.title,
        audience=article.audience,
        updated_at=article.updated_at,
    )


def _show(article: Article) -> ArticleOut:
    return ArticleOut(**_summary(article).model_dump(), body=article.body, version=article.version)


@router.get("")
async def list_articles(
    user: CurrentUser,
    session: SessionDep,
    q: SearchText = "",
    audience: Audience | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ArticleSummary]:
    articles = await service.list_articles(session, user, q, audience, limit)
    return [_summary(article) for article in articles]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_article(body: ArticleIn, user: Staff, session: SessionDep) -> ArticleOut:
    return _show(await service.create_article(session, user, body))


@router.get("/{article_id}")
async def get_article(article_id: UUID, user: CurrentUser, session: SessionDep) -> ArticleOut:
    return _show(await service.get_article(session, user, article_id))


@router.put("/{article_id}")
async def update_article(
    article_id: UUID, body: ArticleUpdate, user: Staff, session: SessionDep
) -> ArticleOut:
    article = await service.get_article(session, user, article_id, lock=True)
    return _show(await service.update_article(session, user, article, body))


@router.get("/{article_id}/revisions")
async def list_revisions(article_id: UUID, user: Staff, session: SessionDep) -> list[RevisionOut]:
    article = await service.get_article(session, user, article_id)
    revisions = await service.list_revisions(session, article)
    return [RevisionOut.model_validate(revision) for revision in revisions]
