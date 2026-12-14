"""Each node returns one replacement update. Routing owns the widening policy."""

from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import Literal

import structlog
from langchain_core.messages import AIMessage

from app.agent.collection import available_queries, search_tool, within_limits
from app.agent.evidence import Ledger, summarize
from app.agent.prompts.search import VERSION, messages
from app.agent.relevance import equivalent_titles, key
from app.agent.schemas.intake import RunProblem
from app.agent.schemas.search import (
    CollectionStats,
    FetchResult,
    SearchAttempt,
    SearchLimits,
    SearchPlan,
    StopReason,
    ToolSelection,
)
from app.agent.state import AgentState, Attempt, SearchState
from app.providers.jobs.base import JobsProvider
from app.providers.llm.budget import Budget, Limiter, estimate
from app.providers.llm.gemini import Selector

logger = structlog.get_logger(__name__)


def plan_search(state: AgentState, source: str, limits: SearchLimits) -> dict:
    """Validate the resolved scope and initialize search plan, ledger, and stats."""
    scope = state.get("scope")

    if (
        not scope
        or state.get("issues")
        or not scope.role
        or not key(scope.role)
        or not scope.country
        or not scope.location
        or scope.geography not in ("country", "city", "statewide")
    ):
        logger.warning("Cannot build search plan from incomplete scope")
        return {
            "problem": RunProblem(
                code="NEEDS_REVISION",
                message="Cannot build a precise search plan.",
                recovery="Provide a specific job title and market.",
            )
        }

    variants = equivalent_titles(scope.role, scope.candidate_titles)
    # A title may omit the level when the snippet confirms it. Keep the
    # independent seniority check even when the provider query is broader.
    prefix, _, title = scope.role.partition(" ")
    if scope.seniority and key(prefix) == key(scope.seniority) and key(title):
        variants = list(dict.fromkeys([title.strip(), *variants]))[:2]

    plan = SearchPlan(
        role=scope.role,
        variants=variants,
        country=scope.country,
        location=scope.location,
        region=scope.region,
        geography=scope.geography,
        work_mode=scope.work_mode,
        seniority=scope.seniority,
        required_skills=scope.required_skills,
        preferred_skills=scope.preferred_skills,
        currency_decision=scope.currency_decision,
        as_of=datetime.now(UTC),
        source=source,
        limits=limits,
        target=state["request"].target,
    )

    logger.info(
        "Search plan initialized",
        source=source,
        country=plan.country,
        geography=plan.geography,
        variants_count=len(variants),
        target=plan.target,
    )
    return dict(
        route="plan",
        plan=plan,
        round_index=0,
        selection=None,
        selection_attempts=[],
        attempts=[local_attempt(0, plan, 0)],
        candidates={},
        eligible_ids=[],
        stats=CollectionStats(),
        warnings=[],
        stop_reason=None,
    )


def local_attempt(index: int, plan: SearchPlan, promoted: int) -> SearchAttempt:
    """Create a placeholder local SearchAttempt for the start of a search round."""
    return SearchAttempt(
        round_index=index,
        days=plan.windows_days[index],
        selection=None,
        pages=[],
        promoted=promoted,
        outcome="local",
    )


def validate_call(state: SearchState, message: object) -> ToolSelection:
    """Verify the model produced one search_jobs tool call matching the active plan."""
    if (
        not isinstance(message, AIMessage)
        or message.invalid_tool_calls
        or len(message.tool_calls) != 1
    ):
        raise ValueError("Expected exactly one tool call")

    call = message.tool_calls[0]
    choice = ToolSelection.model_validate(call["args"])
    plan = state["plan"]

    if (
        call["name"] != "search_jobs"
        or choice.query not in available_queries(state)
        or choice.country != plan.country
        or choice.where != plan.where
        or choice.days != plan.windows_days[state["round_index"]]
    ):
        raise ValueError("Call outside plan")

    return choice


async def choose(
    state: SearchState,
    jobs: JobsProvider,
    select: Selector,
    limiter: Limiter,
    fallback_verified: bool,
    deadline: float,
) -> dict:
    """Ask the selector model to pick one query tool call with repair and transient retry."""
    attempts = state["selection_attempts"].copy()
    budget = Budget(limiter, state.get("usage", []), deadline, fallback_verified, monotonic)
    tool = search_tool(jobs, state, deadline)
    choice = await budget.generate(
        "selection",
        estimate(messages(state, True), ToolSelection),
        lambda model, repair: select(tool, messages(state, repair), model),
        lambda raw: validate_call(state, raw),
    )
    attempts.extend(
        Attempt(model=c.model, outcome=c.outcome)
        for c in budget.calls[len(state.get("usage", [])) :]
    )
    result: dict = dict(
        selection=choice,
        selection_attempts=attempts,
        selection_prompt_version=VERSION,
        usage=budget.calls,
    )
    if choice is None:
        failure = "MODEL_UNAVAILABLE"
        if budget.exhausted:
            failure = "BUDGET_EXHAUSTED"
        elif attempts[-1]["outcome"] == "invalid_output":
            failure = "INVALID_TOOL_CALL"
        result["problem"] = RunProblem(
            code=failure or "INVALID_TOOL_CALL",
            message="Could not obtain a valid search call within budget.",
            recovery="Check model availability and start a new run.",
        )
        logger.error("Search query selection failed", code=result["problem"].code)

    return result


async def fetch(state: SearchState, jobs: JobsProvider, deadline: float) -> dict:
    """Invoke the bound search_jobs tool for the validated selection."""
    choice = state["selection"]
    if not choice:
        raise ValueError("Missing tool selection")

    tool = search_tool(jobs, state, deadline)
    result = await tool.ainvoke(choice.model_dump())

    return {"page_set": FetchResult.model_validate(result)}


def install(state: SearchState) -> dict:
    """Commit the fetched page set into candidates, eligible IDs, and aggregate stats."""
    result = state["page_set"]
    if not result:
        raise ValueError("Missing tool result")

    attempts = [*state["attempts"][:-1], result.attempt]

    return dict(
        page_set=None,
        attempts=attempts,
        candidates=result.candidates,
        eligible_ids=result.eligible_ids,
        stats=summarize(result.candidates, attempts),
    )


def broaden(state: SearchState) -> dict:
    """Advance to the next date window and promote previously too-old candidates locally."""
    plan = state["plan"]
    index = state["round_index"] + 1
    ledger = Ledger(state["candidates"], plan, plan.windows_days[index])
    ledger.promote()
    promoted = len(ledger.eligible) - len(state["eligible_ids"])
    attempts = [*state["attempts"], local_attempt(index, plan, promoted)]
    logger.info(
        "Search window broadened",
        round_index=index,
        days=plan.windows_days[index],
        promoted=promoted,
        eligible=len(ledger.eligible),
    )

    return dict(
        round_index=index,
        selection=None,
        attempts=attempts,
        candidates=ledger.rows,
        eligible_ids=sorted(ledger.eligible),
        stats=summarize(ledger.rows, attempts),
    )


def stalled(state: SearchState) -> bool:
    """Return True if any query's latest search attempt ended due to zero gain or repetition."""
    latest = {a.selection.query: a.outcome for a in state["attempts"] if a.selection}

    return any(outcome in ("zeros", "repeated") for outcome in latest.values())


def stop_reason(state: SearchState) -> StopReason | None:
    """Determine whether collection must stop now and return the corresponding StopReason."""
    plan = state["plan"]
    outcome = state["attempts"][-1].outcome

    if len(state["eligible_ids"]) >= plan.target:
        return "TARGET_MET"

    if outcome == "failure":
        return "PROVIDER_ERROR"

    if problem := state.get("problem"):
        return "BUDGET" if problem.code == "BUDGET_EXHAUSTED" else "MODEL_ERROR"

    # Widening the local age filter costs no provider or model calls. A
    # final page can still contain useful evidence outside the current window.
    promotable = state["round_index"] < len(plan.windows_days) - 1 and any(
        p.exclusions == ["too_old"]
        and p.created
        and plan.as_of - p.created <= timedelta(days=plan.windows_days[-1])
        for p in state["candidates"].values()
    )
    if not within_limits(state) and promotable:
        return None

    if any(a.outcome == "budget" for a in state["attempts"]):
        return "BUDGET"

    if outcome == "local" and available_queries(state):
        return None if within_limits(state) else "BUDGET"

    if state["round_index"] == len(plan.windows_days) - 1:
        return "STALLED" if stalled(state) else "ROUNDS_EXHAUSTED"

    if not available_queries(state) and not promotable:
        return "STALLED" if stalled(state) else "SCOPE_EXHAUSTED"

    return None if within_limits(state) else "BUDGET"


def next_search(state: SearchState) -> Literal["choose", "broaden", "finish"]:
    """Choose the next graph edge after filtering or broadening."""
    reason = stop_reason(state)
    if reason:
        decision: Literal["choose", "broaden", "finish"] = "finish"
    elif (
        state["attempts"][-1].outcome == "local"
        and within_limits(state)
        and available_queries(state)
    ):
        decision = "choose"
    else:
        decision = "broaden"

    logger.debug(
        "Evaluated search routing",
        decision=decision,
        stop_reason=reason,
        round_index=state["round_index"],
        eligible=len(state["eligible_ids"]),
    )
    return decision


def finish(state: SearchState) -> dict:
    """Compute the terminal route, warnings, and problem summary after search completion."""
    reason = stop_reason(state)
    if not reason:
        raise ValueError("Search has not finished")

    warnings = []
    problem = state.get("problem")

    if problem:
        warnings.append(problem.code)

    if reason != "TARGET_MET":
        warnings.extend(["SHORTFALL", reason])

    if stalled(state) and "STALLED" not in warnings:
        warnings.append("STALLED")

    if state["stats"].skipped:
        warnings.append("TRUNCATED")

    if state["stats"].overflow:
        warnings.append("OVERFLOW")

    if state["plan"].required_skills:
        warnings.append("SKILL_FILTER_BIAS")

    if state["eligible_ids"]:
        route, problem = "analysis_ready", None
    elif reason in ("SCOPE_EXHAUSTED", "ROUNDS_EXHAUSTED") and not state["stats"].skipped:
        route = "no_evidence"
    else:
        route = "stop"
        if not problem:
            stats = state["stats"]
            if reason == "BUDGET":
                problem = RunProblem(
                    code="BUDGET_EXHAUSTED",
                    message=(
                        f"Search limit reached after {stats.requests} provider requests. "
                        f"None of the {stats.raw} listings matched all filters."
                    ),
                    recovery="Try a broader title or mark optional skills as preferred.",
                )
            elif reason == "STALLED":
                problem = RunProblem(
                    code="SEARCH_STALLED",
                    message="The search stopped returning new matches.",
                    recovery="Try another job title or widen the location.",
                )
            else:
                problem = RunProblem(
                    code="SOURCE_UNAVAILABLE",
                    message="The job provider could not complete the search.",
                    recovery="Check provider access and quota, then try again.",
                )

    stats = state["stats"]
    if route == "stop":
        logger.warning(
            "Search phase stopped with problem",
            route=route,
            stop_reason=reason,
            problem_code=problem.code if problem else None,
            raw=stats.raw,
            duplicates=stats.duplicates,
            eligible=len(state["eligible_ids"]),
        )
    else:
        logger.info(
            "Search phase finished",
            route=route,
            stop_reason=reason,
            raw=stats.raw,
            duplicates=stats.duplicates,
            eligible=len(state["eligible_ids"]),
            warning_count=len(warnings),
        )

    return dict(route=route, stop_reason=reason, problem=problem, warnings=warnings)
