"""Retry cleanup across the application and saver transaction boundary."""

import structlog
from langgraph.checkpoint.base import BaseCheckpointSaver
from sqlalchemy import delete, func, select, update

from app.db.models import ResearchRun as Run
from app.modules.research.execution import Sessions

logger = structlog.get_logger(__name__)


async def cleanup(sessions: Sessions, saver: BaseCheckpointSaver) -> None:
    """Delete checkpoints and purge expired research runs across DB and saver boundaries."""
    # Only committed terminal rows or expired waits qualify. A concurrent resume
    # either wins the row lock and clears expiry, or sees the purge marker.
    expired = Run.expires_at <= func.now()
    terminal = Run.status.in_(("completed", "failed"))

    async with sessions.begin() as db:
        rows = (
            await db.execute(
                select(Run.id, Run.purge_pending | expired, Run.checkpoint_pending)
                .where(
                    Run.status.not_in(("queued", "running")),
                    Run.purge_pending | expired | (terminal & Run.checkpoint_pending),
                )
                .order_by(Run.expires_at, Run.id)
                .limit(50)
                .with_for_update(skip_locked=True)
            )
        ).all()
        purges = [key for key, purge, _ in rows if purge]

        if purges:
            await db.execute(update(Run).where(Run.id.in_(purges)).values(purge_pending=True))

    if not rows:
        return

    purged_count = 0
    cleared_count = 0
    for key, purge, pending in rows:
        if pending:
            try:
                await saver.adelete_thread(str(key))
            except Exception as exc:
                logger.warning(
                    "Checkpoint cleanup deferred",
                    run_id=str(key),
                    error_type=type(exc).__name__,
                )
                continue

        async with sessions.begin() as db:
            if purge:
                await db.execute(delete(Run).where(Run.id == key, Run.purge_pending))
                purged_count += 1
            else:
                # Housekeeping must not change the user-visible completion timestamp.
                await db.execute(
                    update(Run)
                    .where(Run.id == key, terminal)
                    .values(checkpoint_pending=False, updated_at=Run.updated_at)
                )
                cleared_count += 1

    if purged_count or cleared_count:
        logger.info(
            "Retention cleanup completed",
            purged_runs=purged_count,
            cleared_checkpoints=cleared_count,
        )
