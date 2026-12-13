from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.schemas.clarification import ClarificationResponse
from app.agent.schemas.intake import HiringRequest
from app.agent.schemas.report import Result
from app.api.dependencies import Owner
from app.db.models import ResearchRun
from app.db.session import get_db
from app.modules.research.evidence import evidence_page
from app.modules.research.history import history_page
from app.modules.research.repository import owned_run, report_field
from app.modules.research.schemas import (
    EvidencePage,
    EvidenceQuery,
    HistoryPage,
    HistoryQuery,
    ResultQuery,
    RunView,
)
from app.modules.research.service import create_run, queue_resume
from app.modules.research.stream import observe

router = APIRouter(prefix="/runs", tags=["research"])


Database = Annotated[AsyncSession, Depends(get_db)]


def view(run: ResearchRun) -> RunView:
    """Map a ResearchRun ORM row into its public RunView response schema."""
    fields = {key: getattr(run, key) for key in RunView.model_fields}
    fields["pause"] = run.pause["payload"] if run.pause else None

    return RunView.model_validate(fields)


@router.post("", status_code=202, responses={200: {"model": RunView}})
async def create(
    request: Request,
    response: Response,
    owner: Owner,
    db: Database,
    key: Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[!-~]{1,128}$")],
    body: HiringRequest,
) -> RunView:
    """Create or replay an idempotent research run for the authenticated owner."""
    async with request.app.state.admission:
        run, accepted = await create_run(
            db, owner, key, body, request.app.state.preferences, request.app.state.worker
        )

    response.headers["Location"] = f"/api/v1/runs/{run.id}"
    response.status_code = 202 if accepted else 200

    return view(run)


@router.get("/{id}")
async def status(id: UUID, owner: Owner, db: Database) -> RunView:
    """Return the current status and metadata of an owned research run."""
    return view(await owned_run(db, owner, id))


@router.post("/{id}/resume", status_code=202, responses={200: {"model": RunView}})
async def resume(
    request: Request,
    id: UUID,
    response: Response,
    body: ClarificationResponse,
    owner: Owner,
    db: Database,
) -> RunView:
    """Submit clarification answers to resume a paused research run."""
    run, accepted = await queue_resume(db, owner, id, body, request.app.state.worker)
    response.status_code = 202 if accepted else 200

    return view(run)


@router.get(
    "/{id}/result", response_model=Result, responses={200: {"content": {"text/markdown": {}}}}
)
async def result(
    id: UUID, owner: Owner, db: Database, query: Annotated[ResultQuery, Query()]
) -> Response:
    """Return the completed research report in JSON or Markdown format."""
    value = await report_field(db, owner, id, query.format)

    if query.format == "markdown":
        return Response(value, media_type="text/markdown")

    # Preserve the stored ISO dates and decimal strings.
    return JSONResponse(value)


@router.get("/{id}/evidence")
async def evidence(
    request: Request, id: UUID, owner: Owner, db: Database, query: Annotated[EvidenceQuery, Query()]
) -> EvidencePage:
    """Return a cursor-paginated slice of retained evidence for a completed run."""
    return evidence_page(
        await report_field(db, owner, id, "evidence"),
        id,
        query,
        owner,
        request.app.state.cursor_key,
    )


@router.get("")
async def history(
    request: Request, owner: Owner, db: Database, query: Annotated[HistoryQuery, Query()]
) -> HistoryPage:
    """Return a cursor-paginated history list of research runs owned by the caller."""
    return await history_page(db, owner, query, request.app.state.cursor_key)


@router.get(
    "/{id}/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def stream(id: UUID, request: Request, owner: Owner) -> StreamingResponse:
    """Stream AG-UI state snapshot and lifecycle SSE events for an owned run."""
    return await observe(request, owner, id)
