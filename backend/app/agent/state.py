from typing import Literal, TypedDict

from app.agent.schemas.intake import (
    Exchange,
    HiringRequest,
    Issue,
    PreferenceSnapshot,
    Question,
    RunProblem,
    ScopeDraft,
)

Route = Literal["plan", "clarify", "stop"]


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
