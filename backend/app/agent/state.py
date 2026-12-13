from typing import Annotated, Literal, TypedDict

from app.agent.schemas.analysis import BatchOutcome, BatchRef, combine
from app.agent.schemas.intake import (
    Exchange,
    HiringRequest,
    Issue,
    PreferenceSnapshot,
    Question,
    RunProblem,
    ScopeDraft,
)
from app.agent.schemas.report import FactSet, Result
from app.agent.schemas.search import (
    CollectionStats,
    FetchResult,
    Posting,
    SearchAttempt,
    SearchPlan,
    StopReason,
    ToolSelection,
)
from app.providers.llm.budget import Call

IntakeRoute = Literal["plan", "clarify", "stop"]
Route = Literal["plan", "clarify", "stop", "analysis_ready", "no_evidence", "brief"]


class IntakeInput(TypedDict):
    """Caller-owned bootstrap. No model clients or credentials enter state."""

    run_id: str
    schema_version: int
    policy_version: int
    request: HiringRequest
    defaults: PreferenceSnapshot


class Attempt(TypedDict):
    """Record of a single intake extraction model attempt and its outcome."""

    model: str
    outcome: Literal["valid", "invalid_output", "transient", "unavailable"]


class AgentState(IntakeInput, total=False):
    """Intake replaces its assessment. Clarification appends one exchange per resume."""

    scope: ScopeDraft | None
    issues: list[Issue]
    questions: list[Question]
    exchanges: list[Exchange]
    expires_at: str | None
    active_seconds: float
    problem: RunProblem | None
    intake_attempts: list[Attempt]
    prompt_version: str
    route: Route
    usage: list[Call]


class SearchState(AgentState):
    """Additional channels initialized by planning before any search node runs."""

    plan: SearchPlan
    round_index: int
    selection: ToolSelection | None
    selection_attempts: list[Attempt]
    selection_prompt_version: str
    page_set: FetchResult | None
    candidates: dict[str, Posting]
    eligible_ids: list[str]
    attempts: list[SearchAttempt]
    stats: CollectionStats
    warnings: list[str]
    stop_reason: StopReason | None

    batches: list[BatchRef]
    outcomes: Annotated[dict[str, BatchOutcome], combine]

    facts: FactSet
    result: Result
    markdown: str
