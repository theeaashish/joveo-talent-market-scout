from collections.abc import AsyncGenerator

import structlog
from asyncpg import InterfaceError, PostgresError
from fastapi import Request
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import Settings

logger = structlog.get_logger(__name__)


def create_db_engine(settings: Settings) -> AsyncEngine:
    """Create the configured asyncpg SQLAlchemy engine with hidden bind parameters."""
    return create_async_engine(
        settings.DATABASE_URL,
        pool_pre_ping=True,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        echo=settings.DB_ECHO,
        hide_parameters=True,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create an AsyncSession factory with expire_on_commit and autoflush disabled."""
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


async def get_db(request: Request) -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding one request-scoped AsyncSession with rollback on error."""
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.db_session_factory

    async with session_factory() as session:
        try:
            yield session
        except (SQLAlchemyError, PostgresError, InterfaceError, OSError) as exc:
            logger.error("Database session error; rolling back", error_type=type(exc).__name__)
            await session.rollback()
            raise
        except BaseException:
            await session.rollback()
            raise
