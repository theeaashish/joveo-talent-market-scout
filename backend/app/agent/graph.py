from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic, perf_counter
from typing import Literal, cast

import structlog
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, StateSnapshot

from app.agent.activity import emit
from app.agent.checkpoints import open_checkpointer
from app.agent.nodes import market, search
from app.agent.nodes.clarify import clarify, pending_question_set
from app.agent.nodes.intake import FINALIZATION_SECONDS, intake
from app.agent.routing import after_intake
from app.agent.schemas.clarification import Clarification
from app.agent.schemas.search import SearchLimits
from app.agent.state import AgentState, IntakeInput, SearchState
from app.core.config import Settings
from app.providers.jobs.base import JobsProvider
from app.providers.llm.budget import Budget, Limiter, provider_limiter
from app.providers.llm.gemini import Extractor, Generation, Selector

StageObserver = Callable[[str], Awaitable[None]]
logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class ActiveClock:
    """One monotonic origin per invocation, excluding time waiting for answers."""

    origin: float
    observe: StageObserver | None = None

    async def stage(self, name: str) -> None:
        """Notify the optional stage observer when entering a new graph phase."""
        if self.observe:
            await self.observe(name)

    def deadline(self, limiter: Limiter) -> float:
        """Return the monotonic deadline reserving finalization time."""
        return self.origin + limiter.limits.active_seconds - FINALIZATION_SECONDS

    def elapsed(self) -> float:
        """Return active seconds elapsed since the invocation origin."""
        return monotonic() - self.origin


def active_clock(state: AgentState, runtime: Runtime[ActiveClock]) -> ActiveClock:
    """Return the shared invocation clock or reconstruct one from accumulated active time."""
    # Direct graph.ainvoke calls may omit the shared invocation clock.
    return runtime.context or ActiveClock(monotonic() - state.get("active_seconds", 0.0))


ResearchGraph = CompiledStateGraph[SearchState, ActiveClock, IntakeInput, SearchState]
DEFAULT_LIMITS = SearchLimits()


def build_graph(
    extract: Extractor,
    *,
    markets: Mapping[str, str | None],
    jobs: JobsProvider | None = None,
    select: Selector | None = None,
    analyse: Generation | None = None,
    compose: Generation | None = None,
    batch_size: int = 20,
    limiter: Limiter | None = None,
    limits: SearchLimits = DEFAULT_LIMITS,
    checkpointer: BaseCheckpointSaver | None = None,
    fallback_verified: bool = False,
    pause_ttl_hours: int | None = None,
):
    """Supply confirmed market profiles and a saver for resumable execution."""
    profiles = dict(markets)
    quota = limiter or provider_limiter()
    if (analyse and not jobs) or (compose and not analyse) or not 1 <= batch_size <= 20:
        raise ValueError("Check analysis dependencies and batch size")

    if (jobs is None) != (select is None):
        raise ValueError("Supply both the jobs provider and tool selector")

    if pause_ttl_hours is not None and pause_ttl_hours <= 0:
        raise ValueError("Pause retention must be positive")

    async def assess(state: AgentState):
        """Run the intake node and tag pending clarification turns with the clarify route."""
        turn = len(state.get("exchanges", [])) + 1
        started_at = perf_counter()
        logger.debug("Executing graph node", node="intake", turn=turn)
        await emit("intake_started", turn=turn)
        update = await intake(
            state,
            extract=extract,
            limiter=quota,
            markets=profiles,
            fallback_verified=fallback_verified,
            pause_ttl_hours=pause_ttl_hours,
        )

        if update["questions"]:
            update["route"] = "clarify"

        logger.debug(
            "Graph node completed",
            node="intake",
            turn=turn,
            route=update.get("route"),
            has_problem=bool(update.get("problem")),
            duration_ms=round((perf_counter() - started_at) * 1000, 2),
        )
        return update

    async def plan(state: AgentState, runtime: Runtime[ActiveClock]):
        """Initialize the search plan when a jobs provider is wired, else stop at plan."""
        scope = state.get("scope")
        logger.debug("Executing graph node", node="plan")

        if scope and scope.role and scope.location and scope.country:
            await emit(
                "scope_resolved",
                role=scope.role,
                location=scope.location,
                country=scope.country,
                target=state["request"].target,
            )

        await emit("planning_started")
        await active_clock(state, runtime).stage("plan")

        if jobs is None:
            return {"route": "plan"}

        return search.plan_search(state, jobs.name, limits)

    def after_plan(state: AgentState) -> Literal["choose", "stop"]:
        """Route to tool selection unless planning recorded a terminal problem."""
        route: Literal["choose", "stop"] = "stop" if state.get("problem") else "choose"
        logger.debug("Evaluated conditional route", source_node="plan", target_node=route)
        return route

    def after_choice(state: SearchState) -> Literal["fetch", "finish"]:
        """Route to fetch when a validated selection exists, else finalize."""
        route: Literal["fetch", "finish"] = "fetch" if state["selection"] else "finish"
        logger.debug("Evaluated conditional route", source_node="choose", target_node=route)
        return route

    graph = StateGraph(SearchState, input_schema=IntakeInput, context_schema=ActiveClock)
    graph.add_node("intake", assess)
    graph.add_edge(START, "intake")
    graph.add_conditional_edges("intake", after_intake)
    graph.add_node("clarify", clarify)
    graph.add_edge("clarify", "intake")
    graph.add_node("plan", plan)
    graph.add_node("stop", lambda state: {"route": "stop"})

    if jobs is not None and select is not None:

        async def choose(state: SearchState, runtime: Runtime[ActiveClock]):
            """Select the next search query and update accumulated active time."""
            clock = active_clock(state, runtime)
            started_at = perf_counter()
            logger.debug("Executing graph node", node="choose", round_index=state["round_index"])
            await clock.stage("search")
            update = await search.choose(
                state, jobs, select, quota, fallback_verified, clock.deadline(quota)
            )
            logger.debug(
                "Graph node completed",
                node="choose",
                selected=bool(update.get("selection")),
                duration_ms=round((perf_counter() - started_at) * 1000, 2),
            )

            return {**update, "active_seconds": clock.elapsed()}

        async def fetch(state: SearchState, runtime: Runtime[ActiveClock]):
            """Execute the selected search tool call and update accumulated active time."""
            clock = active_clock(state, runtime)
            started_at = perf_counter()
            logger.debug("Executing graph node", node="fetch", round_index=state["round_index"])

            if choice := state["selection"]:
                await emit("query_selected", **choice.model_dump())

            update = await search.fetch(state, jobs, clock.deadline(quota))
            logger.debug(
                "Graph node completed",
                node="fetch",
                duration_ms=round((perf_counter() - started_at) * 1000, 2),
            )

            return {**update, "active_seconds": clock.elapsed()}

        async def finish(state: SearchState, runtime: Runtime[ActiveClock]):
            """Finalize search route, warnings, and active time."""
            clock = active_clock(state, runtime)
            update = search.finish(state)
            stats = state["stats"]

            await emit(
                "search_finished",
                raw=stats.raw,
                duplicates=stats.duplicates,
                eligible=stats.retained,
                reason=update["stop_reason"],
                exclusions={
                    **stats.exclusions,
                    **({"malformed": stats.malformed} if stats.malformed else {}),
                    **({"skipped": stats.skipped} if stats.skipped else {}),
                },
            )

            return {**update, "active_seconds": clock.elapsed()}

        async def widen(state: SearchState):
            """Expand the search window and record the broadening observation."""
            update = search.broaden(state)
            attempt = update["attempts"][-1]

            await emit(
                "search_broadened",
                days=attempt.days,
                reason="below_target",
                eligible=len(state["eligible_ids"]),
                promoted=attempt.promoted,
            )

            return update

        graph.add_node("choose", choose)
        graph.add_node("fetch", fetch)
        graph.add_node("filter", search.install)
        graph.add_node("broaden", widen)
        graph.add_node("finish", finish)
        graph.add_conditional_edges("plan", after_plan)
        graph.add_conditional_edges("choose", after_choice)
        graph.add_edge("fetch", "filter")
        graph.add_conditional_edges("filter", search.next_search)
        graph.add_conditional_edges("broaden", search.next_search)
        graph.add_node("empty", market.no_evidence)
        graph.add_edge("empty", END)

        def after_search(state: SearchState) -> str:
            """Route after search completion to empty report, analysis partition, or END."""
            if state.get("route") == "no_evidence":
                target = "empty"
            elif state.get("route") == "analysis_ready" and analyse:
                target = "partition"
            else:
                target = END

            logger.debug(
                "Evaluated conditional route",
                source_node="finish",
                target_node=str(target),
                route=state.get("route"),
            )
            return target

        destinations = ["empty", END]
        if analyse is not None:
            destinations.append("partition")

        graph.add_conditional_edges("finish", after_search, destinations)

        if analyse is not None:

            def partition(state: SearchState):
                """Split eligible postings into token-bounded analysis batches."""
                return market.partition(state, quota, batch_size)

            async def analyse_ads(state: SearchState, runtime: Runtime[ActiveClock]):
                """Run LLM extraction across batches under the shared active clock and budget."""
                clock = active_clock(state, runtime)
                started_at = perf_counter()
                await clock.stage("analysis")

                await emit(
                    "analysis_started",
                    batches=len(state["batches"]),
                    postings=len(state["eligible_ids"]),
                )

                budget = Budget(
                    quota,
                    state.get("usage", []),
                    clock.deadline(quota),
                    fallback_verified,
                    monotonic,
                )
                update = await market.analyse(state, analyse, budget)
                logger.debug(
                    "Graph node completed",
                    node="analyse",
                    batches=len(state["batches"]),
                    duration_ms=round((perf_counter() - started_at) * 1000, 2),
                )

                return {**update, "active_seconds": clock.elapsed()}

            async def build_report(state: SearchState, runtime: Runtime[ActiveClock]):
                """Compose the final market brief and update accumulated active seconds."""
                clock = active_clock(state, runtime)
                started_at = perf_counter()
                await clock.stage("report")
                await emit("report_started")

                budget = Budget(
                    quota,
                    state.get("usage", []),
                    clock.deadline(quota),
                    fallback_verified,
                    monotonic,
                )
                update = await market.compose(state, compose, budget)
                logger.debug(
                    "Graph node completed",
                    node="report",
                    route=update.get("route"),
                    duration_ms=round((perf_counter() - started_at) * 1000, 2),
                )

                return {**update, "active_seconds": clock.elapsed()}

            graph.add_node("partition", partition)
            graph.add_node("analyse", analyse_ads)
            graph.add_node("merge", market.merge)
            graph.add_node("report", build_report)
            graph.add_conditional_edges(
                "partition",
                lambda s: "stop" if s.get("problem") else "analyse",
                ["stop", "analyse"],
            )
            graph.add_edge("analyse", "merge")
            graph.add_conditional_edges(
                "merge", lambda s: "stop" if s.get("problem") else "report", ["stop", "report"]
            )
            graph.add_edge("report", END)
    else:
        graph.add_edge("plan", END)

    graph.add_edge("stop", END)

    return graph.compile(checkpointer=checkpointer)


@asynccontextmanager
async def open_graph(
    settings: Settings,
    extract: Extractor,
    *,
    markets: Mapping[str, str | None],
    jobs: JobsProvider | None = None,
    select: Selector | None = None,
    analyse: Generation | None = None,
    compose: Generation | None = None,
    batch_size: int = 20,
    limiter: Limiter | None = None,
    limits: SearchLimits | None = None,
    fallback_verified: bool = False,
) -> AsyncGenerator[ResearchGraph]:
    """Keep one saver open for the lifetime of a persistent graph."""
    async with open_checkpointer(settings.DATABASE_URL) as saver:
        yield build_graph(
            extract,
            markets=markets,
            jobs=jobs,
            select=select,
            analyse=analyse,
            compose=compose,
            batch_size=batch_size,
            limiter=limiter,
            limits=limits
            or SearchLimits(
                max_requests=settings.JOBS_MAX_REQUESTS, page_size=settings.JOBS_PAGE_SIZE
            ),
            checkpointer=saver,
            fallback_verified=fallback_verified,
            pause_ttl_hours=settings.PAUSE_TTL_HOURS,
        )


def pending_clarification(
    snapshot: StateSnapshot, *, accepted: bool = False
) -> Clarification | None:
    """Inspect the latest saved state, never a caller-supplied historical checkpoint."""
    state = cast(AgentState, snapshot.values)
    if (
        not snapshot.next
        and not snapshot.interrupts
        and state.get("route") in ("plan", "stop", "analysis_ready", "no_evidence", "brief")
    ):
        return None

    if snapshot.next != ("clarify",) or len(snapshot.interrupts) != 1:
        raise ValueError("Expected one pending clarification or a completed run")

    pause = pending_question_set(state)
    if snapshot.interrupts[0].value != pause.model_dump(mode="json"):
        raise ValueError("Saved interrupt does not match the pending questions")

    if (
        not accepted
        and pause.expires_at
        and datetime.now(UTC) >= datetime.fromisoformat(pause.expires_at)
    ):
        raise ValueError("This clarification has expired")

    return pause


async def start(
    graph: ResearchGraph, initial: IntakeInput, *, observe: StageObserver | None = None
) -> StateSnapshot:
    """Start a fresh run. The run ID is also the checkpoint thread ID."""
    config: RunnableConfig = {
        "recursion_limit": 64,
        "configurable": {"thread_id": initial["run_id"]},
    }
    if (await graph.aget_state(config)).values:
        logger.warning("Refused to start existing graph thread", thread_id=initial["run_id"])
        raise ValueError("This run already exists")

    logger.debug("Starting graph invocation", thread_id=initial["run_id"])
    await graph.ainvoke(
        initial, config, durability="sync", context=ActiveClock(monotonic(), observe)
    )
    snapshot = await graph.aget_state(config)
    pending_clarification(snapshot)
    logger.debug(
        "Graph invocation finished",
        thread_id=initial["run_id"],
        paused=bool(snapshot.interrupts),
    )

    return snapshot


async def resume(
    graph: ResearchGraph,
    thread_id: str,
    payload: object,
    *,
    observe: StageObserver | None = None,
    accepted_checkpoint: str | None = None,
) -> StateSnapshot:
    """Validate before Command so a malformed submission never writes to the saver."""
    config: RunnableConfig = {"recursion_limit": 64, "configurable": {"thread_id": thread_id}}
    snapshot = await graph.aget_state(config)
    # A reply already committed under the row lock may wait beyond the idle deadline.
    if (
        accepted_checkpoint is not None
        and snapshot.config.get("configurable", {}).get("checkpoint_id") != accepted_checkpoint
    ):
        logger.warning(
            "Checkpoint mismatch while resuming graph",
            thread_id=thread_id,
            expected_checkpoint=accepted_checkpoint,
        )
        raise ValueError("Saved clarification changed")
    pause = pending_clarification(snapshot, accepted=accepted_checkpoint is not None)
    if not pause:
        logger.warning("No pending clarification found during resume", thread_id=thread_id)
        raise ValueError("No pending clarification")

    exchange = pause.validate_response(payload)
    response = {"kind": pause.kind, "pause_id": pause.pause_id, "answers": exchange.answers}

    logger.debug(
        "Resuming graph invocation",
        thread_id=thread_id,
        pause_id=pause.pause_id,
        checkpoint_id=accepted_checkpoint,
    )
    origin = monotonic() - snapshot.values["active_seconds"]
    await graph.ainvoke(
        Command(resume={snapshot.interrupts[0].id: response}),
        config,
        durability="sync",
        context=ActiveClock(origin, observe),
    )
    result = await graph.aget_state(config)
    pending_clarification(result)
    logger.debug(
        "Resumed graph invocation finished",
        thread_id=thread_id,
        paused=bool(result.interrupts),
    )

    return result
