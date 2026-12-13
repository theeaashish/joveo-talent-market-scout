from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import cast

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, StateSnapshot

from app.agent.checkpoints import open_checkpointer
from app.agent.nodes.clarify import clarify, pending_question_set
from app.agent.nodes.intake import intake
from app.agent.routing import after_intake
from app.agent.schemas.clarification import Clarification
from app.agent.state import AgentState, IntakeInput
from app.core.config import Settings
from app.providers.llm.gemini import Extractor


def build_graph(
    extract: Extractor,
    *,
    markets: Mapping[str, str | None],
    checkpointer: BaseCheckpointSaver | None = None,
    fallback_verified: bool = False,
    pause_ttl_hours: int | None = None,
):
    """Supply confirmed market profiles and a saver for resumable execution."""
    profiles = dict(markets)
    if pause_ttl_hours is not None and pause_ttl_hours <= 0:
        raise ValueError("Pause retention must be positive")

    async def assess(state: AgentState):
        """Run the intake node and tag pending clarification turns with the clarify route."""
        update = await intake(
            state,
            extract=extract,
            markets=profiles,
            fallback_verified=fallback_verified,
            pause_ttl_hours=pause_ttl_hours,
        )

        if update["questions"]:
            update["route"] = "clarify"

        return update

    graph = StateGraph(AgentState, input_schema=IntakeInput)
    graph.add_node("intake", assess)
    graph.add_edge(START, "intake")
    graph.add_conditional_edges("intake", after_intake)
    graph.add_node("clarify", clarify)
    graph.add_edge("clarify", "intake")
    graph.add_node("plan", lambda state: {"route": "plan"})
    graph.add_node("stop", lambda state: {"route": "stop"})
    graph.add_edge("plan", END)
    graph.add_edge("stop", END)

    return graph.compile(checkpointer=checkpointer)


@asynccontextmanager
async def open_graph(
    settings: Settings,
    extract: Extractor,
    *,
    markets: Mapping[str, str | None],
    fallback_verified: bool = False,
) -> AsyncGenerator[CompiledStateGraph]:
    """Keep one saver open for the lifetime of a persistent graph."""
    if settings.PAUSE_TTL_HOURS is None:
        raise ValueError("Configure PAUSE_TTL_HOURS for persistent runs")

    async with open_checkpointer(settings.DATABASE_URL) as saver:
        yield build_graph(
            extract,
            markets=markets,
            checkpointer=saver,
            fallback_verified=fallback_verified,
            pause_ttl_hours=settings.PAUSE_TTL_HOURS,
        )


def pending_clarification(snapshot: StateSnapshot) -> Clarification | None:
    """Inspect the latest saved state, never a caller-supplied historical checkpoint."""
    state = cast(AgentState, snapshot.values)
    if not snapshot.next and not snapshot.interrupts and state.get("route") in ("plan", "stop"):
        return None

    if snapshot.next != ("clarify",) or len(snapshot.interrupts) != 1:
        raise ValueError("Expected one pending clarification or a completed run")

    pause = pending_question_set(state)
    if snapshot.interrupts[0].value != pause.model_dump(mode="json"):
        raise ValueError("Saved interrupt does not match the pending questions")

    if pause.expires_at and datetime.now(UTC) >= datetime.fromisoformat(pause.expires_at):
        raise ValueError("This clarification has expired")

    return pause


async def start(graph: CompiledStateGraph, initial: IntakeInput) -> StateSnapshot:
    """Start a fresh run. The run ID is also the checkpoint thread ID."""
    config: RunnableConfig = {"configurable": {"thread_id": initial["run_id"]}}
    if (await graph.aget_state(config)).values:
        raise ValueError("This run already exists")

    await graph.ainvoke(initial, config)
    snapshot = await graph.aget_state(config)
    pending_clarification(snapshot)

    return snapshot


async def resume(graph: CompiledStateGraph, thread_id: str, payload: object) -> StateSnapshot:
    """Validate before Command so a malformed submission never writes to the saver."""
    config: RunnableConfig = {"configurable": {"thread_id": thread_id}}
    snapshot = await graph.aget_state(config)
    pause = pending_clarification(snapshot)
    if not pause:
        raise ValueError("No pending clarification")

    exchange = pause.validate_response(payload)
    response = {"kind": pause.kind, "pause_id": pause.pause_id, "answers": exchange.answers}

    await graph.ainvoke(Command(resume={snapshot.interrupts[0].id: response}), config)
    result = await graph.aget_state(config)
    pending_clarification(result)

    return result
