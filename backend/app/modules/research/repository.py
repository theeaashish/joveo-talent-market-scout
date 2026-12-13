"""Application queries only. Callers own transaction boundaries."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError
from app.db.models import ResearchReport, ResearchRun


def expired(run: ResearchRun) -> bool:
    """Return True if a run is pending purge or has passed its expiration timestamp."""
    return run.purge_pending or (run.expires_at is not None and run.expires_at <= datetime.now(UTC))


async def owned_run(
    db: AsyncSession, owner: str, run_id: UUID, *, lock: bool = False
) -> ResearchRun:
    """Fetch an unexpired ResearchRun belonging to owner, optionally locking FOR UPDATE."""
    query = select(ResearchRun).where(ResearchRun.owner_id == owner, ResearchRun.id == run_id)
    run = await db.scalar(query.with_for_update() if lock else query)

    if run is None or expired(run):
        raise NotFoundError("Research run not found.")

    return run


async def at_capacity(db: AsyncSession, owner: str) -> bool:
    """Return True when the owner has reached active run or queued-start limits."""
    starts = func.count().filter(
        ResearchRun.status == "queued", ResearchRun.action["kind"].astext == "start"
    )
    total, queued = (
        await db.execute(
            select(func.count(), starts)
            .select_from(ResearchRun)
            .where(
                ResearchRun.owner_id == owner,
                ResearchRun.status.in_(["queued", "running", "awaiting_clarification"]),
                ~ResearchRun.purge_pending,
                ResearchRun.expires_at.is_(None) | (ResearchRun.expires_at > func.now()),
            )
        )
    ).one()

    return total >= 5 or queued >= 3


async def report_field(db: AsyncSession, owner: str, run_id: UUID, field: str) -> Any:
    """Fetch a single report column (json, markdown, or evidence) for a completed owned run."""
    run = await owned_run(db, owner, run_id)

    if run.status != "completed":
        raise ConflictError("Research is not complete.", code="RESULT_UNAVAILABLE")

    column = {
        "json": ResearchReport.result,
        "markdown": ResearchReport.markdown,
        "evidence": ResearchReport.evidence,
    }[field]

    return await db.scalar(select(column).where(ResearchReport.run_id == run_id))


async def claim(db: AsyncSession) -> ResearchRun | None:
    """Claim the oldest queued ResearchRun row and transition it to running status."""
    run = await db.scalar(
        select(ResearchRun)
        .where(ResearchRun.status == "queued")
        .order_by(ResearchRun.queued_at, ResearchRun.id)
        .limit(1)
        .with_for_update()
    )

    if run:
        run.status = "running"
        run.started_at = run.started_at or datetime.now(UTC)

    return run


def active_action(work: ResearchRun):
    """Build SQLAlchemy filter predicates matching the currently running run and action."""
    return (
        ResearchRun.id == work.id,
        ResearchRun.status == "running",
        ResearchRun.action == work.action,
    )
