from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, Text, and_, cast, func, or_, select
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.modules.identity.models import User
from supportapp.modules.kb.models import Article, Audience, Revision
from supportapp.modules.kb.schemas import ArticleIn, ArticleUpdate
from supportapp.modules.projects.access import in_visible_project
from supportapp.modules.projects.service import get_project


def visible_articles(user: User) -> ColumnElement[bool]:
    """Every query for articles on behalf of a user must use this."""
    in_project = or_(Article.project_id.is_(None), in_visible_project(user, Article.project_id))
    if user.role.is_staff:
        return in_project
    return and_(in_project, Article.audience == Audience.CUSTOMERS)


async def list_articles(
    session: AsyncSession, user: User, q: str, audience: Audience | None, limit: int
) -> list[Article]:
    """The best matches first, or the latest if there is nothing to search for. An article does
    not need to contain every word, so that half a sentence finds something too."""
    statement = select(Article).where(visible_articles(user)).limit(limit)
    if audience:
        statement = statement.where(Article.audience == audience)
    if q:
        all_words = cast(func.plainto_tsquery("english", q), Text)
        any_word = cast(func.replace(all_words, "&", "|"), TSQUERY)
        statement = statement.where(Article.search.op("@@")(any_word)).order_by(
            func.ts_rank(Article.search, any_word).desc(), Article.id.desc()
        )
    else:
        statement = statement.order_by(Article.updated_at.desc(), Article.id.desc())
    return list(await session.scalars(statement))


async def get_article(
    session: AsyncSession, user: User, article_id: UUID, *, lock: bool = False
) -> Article:
    statement = select(Article).where(Article.id == article_id, visible_articles(user))
    if lock:
        statement = statement.with_for_update(of=Article)
    article = await session.scalar(statement)
    if article is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such article")
    return article


async def _save(session: AsyncSession, actor: User, article: Article, data: ArticleIn) -> Article:
    now = datetime.now(UTC)
    project = await get_project(session, actor, data.project) if data.project else None
    article.project = project
    article.title = data.title
    article.body = data.body
    article.audience = data.audience
    article.updated_at = now
    session.add(article)
    await session.flush()
    session.add(
        Revision(
            article_id=article.id,
            version=article.version,
            title=data.title,
            body=data.body,
            audience=data.audience,
            author=actor,
            created_at=now,
        )
    )
    await session.flush()
    return article


async def create_article(session: AsyncSession, actor: User, data: ArticleIn) -> Article:
    return await _save(session, actor, Article(version=1), data)


async def update_article(
    session: AsyncSession, actor: User, article: Article, data: ArticleUpdate
) -> Article:
    """`article` must have been read with a lock."""
    if article.version != data.version:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "someone else changed this article in the meantime"
        )
    article.version += 1
    return await _save(session, actor, article, data)


async def list_revisions(session: AsyncSession, article: Article) -> list[Revision]:
    """Latest first."""
    statement = (
        select(Revision).where(Revision.article_id == article.id).order_by(Revision.version.desc())
    )
    return list(await session.scalars(statement))
