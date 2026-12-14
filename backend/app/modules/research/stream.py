"""Read-only AG-UI projection. Never hold a transaction while waiting on a client."""

import asyncio
from collections.abc import AsyncIterator
from time import monotonic
from uuid import UUID, uuid5

import structlog
from ag_ui.core import (
    ActivitySnapshotEvent,
    CustomEvent,
    Interrupt,
    RunErrorEvent,
    RunFinishedEvent,
    RunFinishedInterruptOutcome,
    RunFinishedSuccessOutcome,
    RunStartedEvent,
    StateSnapshotEvent,
)
from ag_ui.encoder import EventEncoder
from fastapi import Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select

from app.agent.schemas.clarification import ClarificationResponse
from app.core.exceptions import NotFoundError
from app.db.models import ResearchRun as Run
from app.modules.research.execution import Sessions

POLL_SECONDS = 0.5
HEARTBEAT_SECONDS = 15
logger = structlog.get_logger(__name__)


async def snapshot(sessions: Sessions, owner: str, run_id: UUID) -> tuple[str, dict, list[dict]]:
    """Read the latest owned run state and compute its execution ID for SSE streaming."""
    async with sessions() as db:
        row = (
            await db.execute(
                select(
                    Run.activities,
                    Run.status,
                    Run.stage,
                    Run.result_kind,
                    Run.queued_at,
                    Run.pause["payload"].label("clarification"),
                    Run.problem["code"].astext.label("code"),
                ).where(
                    Run.id == run_id,
                    Run.owner_id == owner,
                    ~Run.purge_pending,
                    Run.expires_at.is_(None) | (Run.expires_at > func.now()),
                )
            )
        ).one_or_none()

    if row is None:
        raise NotFoundError("Research run not found.")

    # A resume starts a new execution within the same research thread.
    execution = str(uuid5(run_id, row.queued_at.isoformat()))

    return (
        execution,
        dict(
            id=str(run_id),
            status=row.status,
            stage=row.stage,
            result_kind=row.result_kind,
            clarification=row.clarification,
            error_code=row.code,
        ),
        row.activities,
    )


def finish(thread: str, execution: str, state: dict) -> RunFinishedEvent | RunErrorEvent:
    """Build the terminal AG-UI RunFinishedEvent or RunErrorEvent for a non-active state."""
    if state["status"] == "failed":
        return RunErrorEvent(code=state["error_code"], message="Research failed. Check run status.")

    pause = state["clarification"]

    if pause:
        interrupt = Interrupt(
            id=pause["pause_id"],
            reason="input_required",
            expires_at=pause["expires_at"],
            response_schema=ClarificationResponse.model_json_schema(),
        )

        return RunFinishedEvent(
            thread_id=thread,
            run_id=execution,
            outcome=RunFinishedInterruptOutcome(interrupts=[interrupt]),
        )

    return RunFinishedEvent(thread_id=thread, run_id=execution, outcome=RunFinishedSuccessOutcome())


async def observe(request: Request, owner: str, run_id: UUID) -> StreamingResponse:
    """Stream AG-UI state snapshots and lifecycle events over SSE for an owned run."""
    sessions: Sessions = request.app.state.db_session_factory
    # Resolve ownership before committing HTTP 200 and switching to event errors.
    execution, initial, initial_history = await snapshot(sessions, owner, run_id)
    encode = EventEncoder().encode
    thread = str(run_id)

    async def events() -> AsyncIterator[str]:
        """Poll run snapshots and yield SSE-formatted AG-UI events until terminal or disconnect."""
        logger.info(
            "SSE stream connected",
            run_id=thread,
            execution_id=execution,
            initial_status=initial["status"],
        )
        yield encode(RunStartedEvent(thread_id=thread, run_id=execution))

        state = initial
        history = initial_history
        last_history = None
        previous = None
        last_send = monotonic()

        while True:
            if history != last_history:
                yield encode(
                    ActivitySnapshotEvent(
                        message_id=f"research-activity-{thread}",
                        activity_type="research.timeline",
                        content={"activities": history},
                        replace=True,
                    )
                )
                last_history = history
                last_send = monotonic()

            if state != previous:
                yield encode(StateSnapshotEvent(snapshot=state))

                status = state["status"]
                yield encode(
                    CustomEvent(
                        name=f"research.{status}",
                        value={"stage": state["stage"], "result_kind": state["result_kind"]},
                    )
                )

                if status not in ("queued", "running"):
                    logger.info(
                        "SSE stream closed on terminal event",
                        run_id=thread,
                        execution_id=execution,
                        status=status,
                        result_kind=state["result_kind"],
                        error_code=state["error_code"],
                    )
                    yield encode(finish(thread, execution, state))
                    return

                previous = state
                last_send = monotonic()
            elif monotonic() - last_send >= HEARTBEAT_SECONDS:
                yield ": heartbeat\n\n"
                last_send = monotonic()

            if request.app.state.worker.done():
                logger.warning(
                    "SSE stream closed because worker is unavailable",
                    run_id=thread,
                    execution_id=execution,
                )
                yield encode(RunErrorEvent(code="WORKER_UNAVAILABLE", message="Check run status."))
                return

            await asyncio.sleep(POLL_SECONDS)

            if await request.is_disconnected():
                logger.info("SSE client disconnected", run_id=thread, execution_id=execution)
                return

            try:
                current, state, history = await snapshot(sessions, owner, run_id)
            except Exception as exc:
                logger.error(
                    "SSE stream failed to read run snapshot",
                    run_id=thread,
                    execution_id=execution,
                    error_type=type(exc).__name__,
                )
                yield encode(RunErrorEvent(code="STREAM_UNAVAILABLE", message="Check run status."))
                return

            if current != execution:
                logger.info(
                    "SSE stream closed due to superseded execution",
                    run_id=thread,
                    execution_id=execution,
                    new_execution_id=current,
                )
                yield encode(
                    RunErrorEvent(code="RUN_CHANGED", message="Reconnect for the new execution.")
                )
                return

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )
