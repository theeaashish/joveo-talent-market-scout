import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from time import monotonic

from app.agent.prompts.intake import VERSION, IntakeContext
from app.agent.questions import QUESTIONS, questions_for
from app.agent.schemas.intake import ExtractedScope, HiringRequest, PreferenceSnapshot, RunProblem
from app.agent.scope import resolve
from app.agent.state import AgentState, Attempt
from app.providers.llm.gemini import FALLBACK, PRIMARY, Extractor, Unavailable

ACTIVE_SECONDS = 480
FINALIZATION_SECONDS = 10
GENERATION_SECONDS = 35


def assess_scope(
    state: AgentState,
    data: ExtractedScope,
    markets: Mapping[str, str | None],
    pause_ttl_hours: int | None,
) -> dict[str, object]:
    """Resolve extracted scope fields and build clarification questions or a terminal problem."""
    scope, issues = resolve(state, data, markets)
    problem = None
    questions = []
    expires_at = None

    if scope.country and scope.country not in markets:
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
            problem = RunProblem(
                code="NEEDS_REVISION",
                message=f"Still unclear: {fields}.",
                recovery=" ".join(QUESTIONS[issue.field] for issue in issues),
            )
        elif pause_ttl_hours is not None:
            expires_at = (datetime.now(UTC) + timedelta(hours=pause_ttl_hours)).isoformat()

    return dict(
        scope=scope, issues=issues, questions=questions, expires_at=expires_at, problem=problem
    )


async def intake(
    state: AgentState,
    *,
    extract: Extractor,
    markets: Mapping[str, str | None],
    fallback_verified: bool,
    pause_ttl_hours: int | None,
) -> dict[str, object]:
    """Run scope extraction with active-budget tracking, schema repair, and transient retries."""
    # Only active work spans this timer. A fresh monotonic origin is safe after restart.
    started = monotonic()
    used = state.get("active_seconds", 0.0)
    deadline = started + ACTIVE_SECONDS - FINALIZATION_SECONDS - used

    state = {
        **state,
        "request": HiringRequest.model_validate(state["request"]),
        "defaults": PreferenceSnapshot.model_validate(state["defaults"]),
    }
    exchanges = state.get("exchanges", [])
    context = IntakeContext(state["request"], list(markets), exchanges)
    attempts: list[Attempt] = list(state.get("intake_attempts", []))

    model = PRIMARY
    correction = False
    result = None
    retry_exceeds_budget = False

    for index in range(2):
        remaining = deadline - monotonic()
        if remaining <= 0:
            break

        try:
            async with asyncio.timeout(min(remaining, GENERATION_SECONDS)):
                raw = await extract(context, model, correction)
            data = ExtractedScope.model_validate(raw)
            result = assess_scope(state, data, markets, pause_ttl_hours)
        except ValueError:
            attempts.append(Attempt(model=model, outcome="invalid_output"))
            correction = True
            if fallback_verified:
                model = FALLBACK
        except (Unavailable, TimeoutError) as exc:
            delay = exc.delay if isinstance(exc, Unavailable) else 1
            attempts.append(
                Attempt(model=model, outcome="unavailable" if delay is None else "transient")
            )

            if index or delay is None:
                break

            if monotonic() + delay >= deadline:
                retry_exceeds_budget = True
                break

            await asyncio.sleep(delay)
        else:
            attempts.append(Attempt(model=model, outcome="valid"))
            break

    elapsed = monotonic()

    if result is None:
        exhausted = retry_exceeds_budget or elapsed >= deadline
        result = dict(
            scope=state.get("scope"),
            issues=state.get("issues", []),
            questions=[],
            expires_at=None,
            problem=RunProblem(
                code="BUDGET_EXHAUSTED" if exhausted else "MODEL_UNAVAILABLE",
                message="Active time exhausted."
                if exhausted
                else "Could not validate the hiring scope.",
                recovery="Try again later.",
            ),
        )

    return dict(
        **result,
        exchanges=exchanges,
        active_seconds=used + (elapsed - started),
        intake_attempts=attempts,
        prompt_version=VERSION,
    )
