from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import TypedDict

import structlog

from app.agent.prompts.intake import VERSION, IntakeContext, messages
from app.agent.questions import QUESTIONS, questions_for
from app.agent.schemas.intake import (
    ExtractedScope,
    HiringRequest,
    Issue,
    PreferenceSnapshot,
    Question,
    RunProblem,
    ScopeDraft,
)
from app.agent.scope import resolve
from app.agent.state import AgentState, Attempt
from app.providers.llm.budget import Budget, Limiter, estimate
from app.providers.llm.gemini import Extractor

FINALIZATION_SECONDS = 10
logger = structlog.get_logger(__name__)


class ScopeAssessment(TypedDict):
    """Structured outcome returned by intake scope assessment."""

    scope: ScopeDraft | None
    issues: list[Issue]
    questions: list[Question]
    expires_at: str | None
    problem: RunProblem | None


def assess_scope(
    state: AgentState,
    data: ExtractedScope,
    markets: Mapping[str, str | None],
    pause_ttl_hours: int | None,
) -> ScopeAssessment:
    """Resolve extracted scope fields and build clarification questions or a terminal problem."""
    scope, issues = resolve(state, data, markets)
    problem = None
    questions = []
    expires_at = None

    if scope.country and scope.country not in markets:
        logger.warning("Scope rejected for unsupported market", country=scope.country)
        problem = RunProblem(
            code="UNSUPPORTED_MARKET",
            message="The requested market is unavailable.",
            recovery="Choose a supported market.",
        )
    elif issues:
        questions = questions_for(
            issues, scope, data.suggestions, markets, state.get("exchanges", [])
        )

        if not questions:
            fields = ", ".join(issue.field.replace("_", " ") for issue in issues)
            logger.warning(
                "Scope unresolved after clarification limits",
                issue_fields=[issue.field for issue in issues],
            )
            problem = RunProblem(
                code="NEEDS_REVISION",
                message=f"Still unclear: {fields}.",
                recovery=" ".join(QUESTIONS[issue.field] for issue in issues),
            )
        elif pause_ttl_hours is not None:
            expires_at = (datetime.now(UTC) + timedelta(hours=pause_ttl_hours)).isoformat()

    return ScopeAssessment(
        scope=scope, issues=issues, questions=questions, expires_at=expires_at, problem=problem
    )


async def intake(
    state: AgentState,
    *,
    extract: Extractor,
    limiter: Limiter,
    markets: Mapping[str, str | None],
    fallback_verified: bool,
    pause_ttl_hours: int | None,
) -> dict[str, object]:
    """Run scope extraction with active-budget tracking, schema repair, and transient retries."""
    # Only active work spans this timer. A fresh monotonic origin is safe after restart.
    started = monotonic()
    used = state.get("active_seconds", 0.0)
    deadline = started + limiter.limits.active_seconds - FINALIZATION_SECONDS - used

    state = {
        **state,
        "request": HiringRequest.model_validate(state["request"]),
        "defaults": PreferenceSnapshot.model_validate(state["defaults"]),
    }
    exchanges = state.get("exchanges", [])
    context = IntakeContext(state["request"], list(markets), exchanges)
    attempts: list[Attempt] = list(state.get("intake_attempts", []))

    budget = Budget(limiter, state.get("usage", []), deadline, fallback_verified, monotonic)
    result = await budget.generate(
        "intake",
        estimate(messages(context, True), ExtractedScope),
        lambda model, repair: extract(context, model, repair),
        lambda raw: assess_scope(
            state, ExtractedScope.model_validate(raw), markets, pause_ttl_hours
        ),
    )
    attempts.extend(
        Attempt(model=c.model, outcome=c.outcome)
        for c in budget.calls[len(state.get("usage", [])) :]
    )

    elapsed = monotonic()
    duration_ms = round((elapsed - started) * 1000, 2)

    if result is None:
        exhausted = budget.exhausted or elapsed >= deadline
        code = "BUDGET_EXHAUSTED" if exhausted else "MODEL_UNAVAILABLE"
        logger.error(
            "Scope extraction failed",
            code=code,
            exhausted=exhausted,
            attempts=len(attempts),
            duration_ms=duration_ms,
        )
        result = ScopeAssessment(
            scope=state.get("scope"),
            issues=state.get("issues", []),
            questions=[],
            expires_at=None,
            problem=RunProblem(
                code=code,
                message="Model or execution budget exhausted."
                if exhausted
                else "Could not validate the hiring scope.",
                recovery="Try again later.",
            ),
        )
    elif (problem := result["problem"]) is not None:
        logger.warning(
            "Scope validation produced problem",
            code=problem.code,
            duration_ms=duration_ms,
        )
    elif result["questions"]:
        logger.info(
            "Scope requires clarification",
            turn=len(exchanges) + 1,
            question_count=len(result["questions"]),
            issue_fields=[issue.field for issue in result["issues"]],
            duration_ms=duration_ms,
        )
    elif (scope := result["scope"]) is not None:
        logger.info(
            "Scope extracted and validated",
            turn=len(exchanges) + 1,
            country=scope.country,
            geography=scope.geography,
            work_mode=scope.work_mode,
            duration_ms=duration_ms,
            success=True,
        )

    return dict(
        **result,
        exchanges=exchanges,
        active_seconds=used + (elapsed - started),
        intake_attempts=attempts,
        usage=budget.calls,
        prompt_version=VERSION,
    )
