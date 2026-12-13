from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ResearchRun as Run
from app.modules.research.cursors import Cursor
from app.modules.research.schemas import HistoryPage, HistoryQuery, RunSummary


async def history_page(
    db: AsyncSession, owner: str, query: HistoryQuery, secret: bytes
) -> HistoryPage:
    """Return a cursor-paginated history page of active research runs for the owner."""
    cursor = Cursor(secret, ("runs", owner, query.status, "created_at desc,id desc"))
    statement = select(
        Run.id,
        Run.status,
        Run.result_kind,
        Run.created_at,
        Run.updated_at,
        Run.finished_at,
        Run.expires_at,
        func.coalesce(Run.resolved_scope["role"].astext, Run.request["role"].astext).label("role"),
        func.coalesce(Run.resolved_scope["location"].astext, Run.request["location"].astext).label(
            "location"
        ),
    ).where(
        Run.owner_id == owner,
        ~Run.purge_pending,
        Run.expires_at.is_(None) | (Run.expires_at > func.now()),
    )

    if query.status:
        statement = statement.where(Run.status == query.status)

    if query.cursor is not None:
        created, run_id = cursor.decode(query.cursor).split("|")
        statement = statement.where(
            tuple_(Run.created_at, Run.id) < (datetime.fromisoformat(created), UUID(run_id))
        )

    rows = await db.execute(
        statement.order_by(Run.created_at.desc(), Run.id.desc()).limit(query.limit + 1)
    )
    items = [RunSummary.model_validate(row) for row in rows.mappings()]
    next_cursor = None

    if len(items) > query.limit:
        items.pop()
        last = items[-1]
        next_cursor = cursor.encode(f"{last.created_at.isoformat()}|{last.id}")

    return HistoryPage(items=items, next_cursor=next_cursor)
