from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.agent.schemas.clarification import Clarification
from app.agent.schemas.intake import HiringRequest, ScopeDraft


class Problem(BaseModel):
    """Public error summary surfaced on a failed research run."""

    code: str
    message: str
    next_action: str
    retryable: bool


class RunView(BaseModel):
    """Public status projection for a research run."""

    id: UUID
    status: Literal["queued", "running", "awaiting_clarification", "completed", "failed"]
    stage: Literal["intake", "plan", "search", "analysis", "report", "finished"]
    created_at: datetime
    updated_at: datetime
    expires_at: datetime | None
    request: HiringRequest
    resolved_scope: ScopeDraft | None
    pause: Clarification | None
    result_kind: Literal["no_evidence", "brief"] | None
    warnings: list[str]
    problem: Problem | None


class ResultQuery(BaseModel, extra="forbid"):
    """Query parameters controlling output format for the run result endpoint."""

    format: Literal["json", "markdown"] = "json"


class EvidenceQuery(BaseModel, extra="forbid"):
    """Query parameters for cursor-paginated inspection of retained report evidence."""

    fact_id: str | None = Field(default=None, min_length=1, max_length=200)
    set: Literal["support", "base"] = "support"
    cursor: str | None = Field(default=None, max_length=100)
    limit: int = Field(default=20, ge=1, le=100)


class EvidencePage(BaseModel):
    """Paginated evidence slice with an opaque cursor for the next page."""

    items: list[dict]
    next_cursor: str | None
