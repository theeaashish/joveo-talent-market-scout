import asyncio
from typing import Annotated

import structlog
from asyncpg import InterfaceError, PostgresError
from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.db.session import get_db
from app.modules.research.service import require_worker

health_router = APIRouter(prefix="/health", tags=["health"])
logger = structlog.get_logger(__name__)


@health_router.get("/live")
async def liveness() -> dict[str, str]:
    """Return process liveness status without external dependencies."""
    return {"status": "ok"}


@health_router.get("/ready")
async def readiness(
    request: Request, session: Annotated[AsyncSession, Depends(get_db)]
) -> dict[str, str]:
    """Verify the background worker is alive and PostgreSQL responds within timeout."""
    worker = getattr(request.app.state, "worker", None)

    if worker is not None:
        require_worker(worker)

    timeout = get_settings().DB_HEALTHCHECK_TIMEOUT_SECONDS

    try:
        async with asyncio.timeout(timeout):
            await session.execute(text("SELECT 1"))
    except (TimeoutError, SQLAlchemyError, OSError, PostgresError, InterfaceError) as exc:
        logger.warning(
            "Database readiness check failed",
            error_type=type(exc).__name__,
            timeout_seconds=timeout,
        )
        raise AppError(
            "Database is unavailable",
            status_code=503,
            code="DATABASE_UNAVAILABLE",
        ) from exc

    return {"status": "ready", "database": "ok"}
