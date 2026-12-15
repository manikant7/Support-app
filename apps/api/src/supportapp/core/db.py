from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from enum import StrEnum
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, HTTPException, status
from psycopg.errors import ForeignKeyViolation, UniqueViolation
from sqlalchemy import Enum, MetaData
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from supportapp.core.config import get_settings


class Base(DeclarativeBase):
    # Explicit names keep constraints addressable in later migrations.
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


@lru_cache
def get_engine() -> AsyncEngine:
    settings = get_settings()
    return create_async_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 5},
    )


@lru_cache
def _session_factory() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


@asynccontextmanager
async def transaction() -> AsyncGenerator[AsyncSession]:
    """A session that commits on success and rolls back on error."""
    async with _session_factory().begin() as session:
        yield session


async def _request_session() -> AsyncGenerator[AsyncSession]:
    async with transaction() as session:
        yield session


# scope="function" commits before the response is sent, so a client never receives a
# success response for a transaction that then fails to commit.
SessionDep = Annotated[AsyncSession, Depends(_request_session, scope="function")]


def enum_column[E: StrEnum](enum: type[E]) -> Enum:
    """Store an enum's values as text, so adding a value needs no migration."""
    return Enum(
        enum, native_enum=False, length=20, values_callable=lambda e: [item.value for item in e]
    )


def contains(text: str) -> str:
    """A LIKE pattern (backslash escapes) that matches `text` literally, anywhere."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


@asynccontextmanager
async def conflict_if_duplicate(session: AsyncSession, message: str) -> AsyncGenerator[None]:
    """Turn a unique constraint violation inside the block into a 409 response."""
    try:
        async with session.begin_nested():
            yield
    except IntegrityError as error:
        if isinstance(error.orig, UniqueViolation):
            raise HTTPException(status.HTTP_409_CONFLICT, message) from error
        raise


@asynccontextmanager
async def conflict_if_in_use(session: AsyncSession, message: str) -> AsyncGenerator[None]:
    """Turn the deletion of something that is still referred to into a 409 response."""
    try:
        async with session.begin_nested():
            yield
    except IntegrityError as error:
        if isinstance(error.orig, ForeignKeyViolation):
            raise HTTPException(status.HTTP_409_CONFLICT, message) from error
        raise
