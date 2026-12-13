"""Each node returns one replacement update. Routing owns the widening policy."""

import asyncio
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import Literal

from langchain_core.messages import AIMessage

from app.agent.collection import available_queries, search_tool, within_limits
from app.agent.evidence import Ledger, summarize
from app.agent.nodes.intake import GENERATION_SECONDS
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
from app.providers.llm.gemini import FALLBACK, PRIMARY, Selector, Unavailable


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
        return {
            "problem": RunProblem(
                code="NEEDS_REVISION",
                message="Cannot build a precise search plan.",
                recovery="Provide a specific job title and market.",
            )
        }

    plan = SearchPlan(
        role=scope.role,
        variants=equivalent_titles(scope.role, scope.candidate_titles),
        country=scope.country,
        location=scope.location,
        region=scope.region,
        geography=scope.geography,
        work_mode=scope.work_mode,
        seniority=scope.seniority,
        required_skills=scope.required_skills,
        currency_decision=scope.currency_decision,
        as_of=datetime.now(UTC),
        source=source,
        limits=limits,
        target=state["request"].target,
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


def validate_call(state: SearchState, message: AIMessage) -> ToolSelection:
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
    fallback_verified: bool,
    deadline: float,
) -> dict:
    """Ask the selector model to pick one query tool call with repair and transient retry."""
    attempts = state["selection_attempts"].copy()
    model = PRIMARY
    correction = False
    choice = None
    failure = None

    for index in range(2):
        remaining = deadline - monotonic()
        if remaining <= 0:
            failure = "BUDGET_EXHAUSTED"
            break

        try:
            async with asyncio.timeout(min(remaining, GENERATION_SECONDS)):
                message = await select(
                    search_tool(jobs, state, deadline), messages(state, correction), model
                )
            choice = validate_call(state, message)
        except ValueError:
            failure = "INVALID_TOOL_CALL"
            attempts.append(Attempt(model=model, outcome="invalid_output"))
            correction = True
            if fallback_verified:
                model = FALLBACK
        except (Unavailable, TimeoutError) as exc:
            failure = "MODEL_UNAVAILABLE"
            delay = exc.delay if isinstance(exc, Unavailable) else 1
            attempts.append(
                Attempt(model=model, outcome="unavailable" if delay is None else "transient")
            )

            if delay is None or index:
                break

            if monotonic() + delay >= deadline:
                failure = "BUDGET_EXHAUSTED"
                break

            await asyncio.sleep(delay)
        else:
            attempts.append(Attempt(model=model, outcome="valid"))
            break

    result: dict = dict(
        selection=choice, selection_attempts=attempts, selection_prompt_version=VERSION
    )

    if choice is None:
        result["problem"] = RunProblem(
            code=failure or "INVALID_TOOL_CALL",
            message="Could not obtain a valid search call within budget.",
            recovery="Check model availability and start a new run.",
        )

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

    if outcome == "budget":
        return "BUDGET"

    if outcome == "local" and available_queries(state):
        return None if within_limits(state) else "BUDGET"

    if state["round_index"] == len(plan.windows_days) - 1:
        return "STALLED" if stalled(state) else "ROUNDS_EXHAUSTED"

    if not available_queries(state) and not any(
        p.exclusions == ["too_old"]
        and p.created
        and plan.as_of - p.created <= timedelta(days=plan.windows_days[-1])
        for p in state["candidates"].values()
    ):
        return "STALLED" if stalled(state) else "SCOPE_EXHAUSTED"

    return None if within_limits(state) else "BUDGET"


def next_search(state: SearchState) -> Literal["choose", "broaden", "finish"]:
    """Choose the next graph edge after filtering or broadening."""
    if stop_reason(state):
        return "finish"

    if state["attempts"][-1].outcome == "local" and available_queries(state):
        return "choose"

    return "broaden"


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
            problem = RunProblem(
                code="BUDGET_EXHAUSTED"
                if reason == "BUDGET"
                else "SEARCH_STALLED"
                if reason == "STALLED"
                else "SOURCE_UNAVAILABLE",
                message="Collection ended without a complete search or usable evidence.",
                recovery="Check the search history, provider access and budget before retrying.",
            )

    return dict(route=route, stop_reason=reason, problem=problem, warnings=warnings)
