import asyncio
from typing import Annotated

from asyncpg import InterfaceError, PostgresError
from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.db.session import get_db

health_router = APIRouter(prefix="/health", tags=["health"])


@health_router.get("/live")
async def liveness() -> dict[str, str]:
    return {"status": "ok"}


@health_router.get("/ready")
async def readiness(session: Annotated[AsyncSession, Depends(get_db)]) -> dict[str, str]:
    timeout = get_settings().DB_HEALTHCHECK_TIMEOUT_SECONDS
    try:
        async with asyncio.timeout(timeout):
            await session.execute(text("SELECT 1"))
    except (TimeoutError, SQLAlchemyError, OSError, PostgresError, InterfaceError) as exc:
        raise AppError(
            "Database is unavailable",
            status_code=503,
            code="DATABASE_UNAVAILABLE",
        ) from exc
    return {"status": "ready", "database": "ok"}
