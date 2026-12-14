"""Translate one committed action into a graph invocation and an atomic projection."""

from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import cast

import structlog
from langgraph.types import StateSnapshot
from psycopg import Error as CheckpointError
from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from structlog.contextvars import bound_contextvars

from app.agent.activity import observing
from app.agent.graph import ResearchGraph, StageObserver, pending_clarification, resume, start
from app.agent.schemas.intake import HiringRequest, PreferenceSnapshot
from app.agent.state import IntakeInput, SearchState
from app.core.config import get_settings
from app.db.models import ResearchReport, ResearchRun
from app.modules.research.activity import append
from app.modules.research.evidence import build_index
from app.modules.research.repository import active_action

type Sessions = async_sessionmaker[AsyncSession]
logger = structlog.get_logger(__name__)


class RecoveryRequired(Exception):
    """Raised when saved checkpoint state is missing or inconsistent with the queued action."""


def failure(code: str, message: str) -> dict:
    """Build a non-retryable public problem dictionary for a failed research run."""
    return dict(
        code=code, message=message, next_action="Submit a new run with a new key.", retryable=False
    )


def terminal(hours: int, problem: dict | None = None) -> dict:
    """Build column updates transitioning a ResearchRun to completed or failed with expiry."""
    now = datetime.now(UTC)

    return dict(
        status="failed" if problem else "completed",
        stage="finished",
        action=None,
        problem=problem,
        finished_at=now,
        # PostgreSQL LEAST ignores a null provider deadline. Recovery uses this same cap.
        expires_at=func.least(ResearchRun.expires_at, now + timedelta(hours=hours)),
    )


async def recover(db: AsyncSession, hours: int) -> None:
    """Mark any runs left in running status on worker startup as EXECUTION_INTERRUPTED."""
    problem = failure(
        "EXECUTION_INTERRUPTED", "Execution stopped. External calls may have occurred."
    )

    stranded = list(
        await db.scalars(
            select(ResearchRun).where(ResearchRun.status == "running").with_for_update()
        )
    )

    for run in stranded:
        await db.execute(
            update(ResearchRun)
            .where(*active_action(run))
            .values(
                **terminal(hours, problem),
                activities=append(run.activities, "failed", code=problem["code"]),
            )
        )
        logger.warning(
            "Marked stranded research run as interrupted",
            run_id=str(run.id),
            code=problem["code"],
        )

    if stranded:
        logger.warning(
            "Startup recovery completed for stranded runs",
            recovered_count=len(stranded),
        )


def pause_record(snapshot: StateSnapshot, *, accepted: bool = False) -> dict | None:
    """Extract the checkpointed pause metadata and clarification payload, if paused."""
    pause = pending_clarification(snapshot, accepted=accepted)

    if not pause:
        return None

    return dict(
        checkpoint_id=snapshot.config.get("configurable", {})["checkpoint_id"],
        ordinal=len(snapshot.values.get("exchanges", [])) + 1,
        payload=pause.model_dump(mode="json"),
    )


async def invoke(graph: ResearchGraph, work: ResearchRun, observe: StageObserver) -> StateSnapshot:
    """Start or resume the LangGraph workflow for a claimed ResearchRun action."""
    thread = str(work.id)
    action = work.action

    if not action or (work.schema_version, work.policy_version) != (1, 1):
        raise RecoveryRequired

    if action["kind"] == "start":
        initial = IntakeInput(
            run_id=thread,
            schema_version=work.schema_version,
            policy_version=work.policy_version,
            request=HiringRequest.model_validate(work.request),
            defaults=PreferenceSnapshot.model_validate(work.defaults),
        )

        return await start(graph, initial, observe=observe)

    saved = await graph.aget_state({"configurable": {"thread_id": thread}})

    try:
        if (
            saved.values.get("run_id") != thread
            or saved.values.get("schema_version") != work.schema_version
            or saved.values.get("policy_version") != work.policy_version
            or pause_record(saved, accepted=True) != action["pause"]
        ):
            raise RecoveryRequired
    except (KeyError, TypeError, ValueError) as exc:
        raise RecoveryRequired from exc

    return await resume(
        graph,
        thread,
        action["response"],
        observe=observe,
        accepted_checkpoint=action["pause"]["checkpoint_id"],
    )


def projection(snapshot: StateSnapshot, hours: int) -> tuple[dict, ResearchReport | None]:
    """Project a finished or paused graph snapshot into ResearchRun and ResearchReport updates."""
    state = cast(SearchState, snapshot.values)
    scope = state.get("scope")
    values: dict = dict(
        resolved_scope=scope.model_dump(mode="json") if scope else None,
        warnings=state.get("warnings", []),
        usage=[call.model_dump(mode="json") for call in state.get("usage", [])],
    )
    pause = pause_record(snapshot)

    if pause:
        values.update(
            status="awaiting_clarification",
            pause=pause,
            action=None,
            paused_at=datetime.now(UTC),
            expires_at=datetime.fromisoformat(pause["payload"]["expires_at"]),
        )

        return values, None

    problem = state.get("problem")

    if problem:
        values.update(
            terminal(
                hours,
                dict(
                    code=problem.code,
                    message=problem.message,
                    next_action=problem.recovery,
                    retryable=problem.code
                    in {"MODEL_UNAVAILABLE", "SOURCE_UNAVAILABLE", "BUDGET_EXHAUSTED"},
                ),
            )
        )

        return values, None

    result = state["result"]
    values.update(terminal(hours), result_kind=result.kind)

    return values, ResearchReport(
        kind=result.kind,
        result=result.model_dump(mode="json"),
        markdown=state["markdown"],
        evidence=build_index(state),
    )


async def execute(sessions: Sessions, graph: ResearchGraph, work: ResearchRun, hours: int) -> None:
    """Invoke the graph for a claimed run and atomically persist the resulting projection."""

    async def observe(stage: str) -> None:
        """Persist stage transitions on the active ResearchRun row."""
        changes: dict = {"stage": stage}
        provider_hours = get_settings().PROVIDER_TTL_HOURS

        if stage == "search" and provider_hours:
            # Start conservatively before the first retrieval. Later rounds cannot extend it.
            changes["expires_at"] = func.coalesce(
                ResearchRun.expires_at, datetime.now(UTC) + timedelta(hours=provider_hours)
            )

        async with sessions.begin() as db:
            await db.execute(update(ResearchRun).where(*active_action(work)).values(**changes))

        logger.info("Research stage updated", stage=stage)

    locked_history = select(ResearchRun.activities).where(*active_action(work)).with_for_update()

    async def record(kind: str, payload: dict) -> None:
        """Append a public activity entry while holding the row lock for the active action."""
        async with sessions.begin() as db:
            history = await db.scalar(locked_history)

            if history is None:
                raise RecoveryRequired

            updated = append(history, kind, **payload)

            if updated is not history:
                await db.execute(
                    update(ResearchRun).where(*active_action(work)).values(activities=updated)
                )

        if kind == "fetch_started":
            logger.info(
                "Job search fetch started", page=payload.get("page"), days=payload.get("days")
            )
        elif kind == "fetch_retry":
            logger.warning(
                "Retrying job search fetch", page=payload.get("page"), days=payload.get("days")
            )
        elif kind == "fetch_failed":
            logger.error(
                "Job search fetch failed", page=payload.get("page"), days=payload.get("days")
            )
        elif kind == "page_filtered":
            logger.info(
                "Job search page filtered",
                page=payload.get("page"),
                days=payload.get("days"),
                raw=payload.get("raw"),
                duplicates=payload.get("duplicates"),
                eligible=payload.get("eligible"),
            )

    report = None
    started_at = perf_counter()
    action_kind = work.action["kind"] if work.action else None

    try:
        with bound_contextvars(run_id=str(work.id)), observing(record):
            logger.info(
                "Research run started" if action_kind == "start" else "Research run resumed",
                action_kind=action_kind,
            )
            snapshot = await invoke(graph, work, observe)
        values, report = projection(snapshot, hours)
        values["warnings"] = list(dict.fromkeys([*work.warnings, *values["warnings"]]))
    except (CheckpointError, SQLAlchemyError) as exc:
        # Never turn unavailable persistence into a missing checkpoint or retry an uncertain write.
        logger.error(
            "Persistence error during research execution",
            run_id=str(work.id),
            error_type=type(exc).__name__,
            duration_ms=round((perf_counter() - started_at) * 1000, 2),
        )
        raise
    except RecoveryRequired:
        logger.error(
            "Research checkpoint recovery required",
            run_id=str(work.id),
            duration_ms=round((perf_counter() - started_at) * 1000, 2),
        )
        values = terminal(
            hours, failure("RECOVERY_REQUIRED", "Saved clarification is unavailable.")
        )
    except Exception as exc:
        logger.error(
            "Research execution failed",
            run_id=str(work.id),
            error_type=type(exc).__name__,
            duration_ms=round((perf_counter() - started_at) * 1000, 2),
        )
        values = terminal(hours, failure("EXECUTION_FAILED", "Research could not finish."))

    duration_ms = round((perf_counter() - started_at) * 1000, 2)

    async with sessions.begin() as db:
        history = await db.scalar(locked_history)

        if history is None:
            logger.warning(
                "Skipped projection because run action is no longer active", run_id=str(work.id)
            )
            return

        if pause := values.get("pause"):
            values["activities"] = append(
                history,
                "clarification_requested",
                turn=pause["ordinal"],
                questions=len(pause["payload"]["questions"]),
            )
        elif report:
            values["activities"] = append(history, "completed", result_kind=report.kind)
        else:
            values["activities"] = append(history, "failed", code=values["problem"]["code"])

        # A stale action must not publish a report, even if its graph finished.
        run_id = await db.scalar(
            update(ResearchRun)
            .where(*active_action(work))
            .values(**values)
            .returning(ResearchRun.id)
        )

        if run_id is None:
            logger.warning("Skipped report publication for stale action", run_id=str(work.id))
            return

        if report:
            report.run_id = run_id
            db.add(report)

    if pause:
        logger.info(
            "Clarification requested",
            run_id=str(work.id),
            turn=pause["ordinal"],
            questions=len(pause["payload"]["questions"]),
            duration_ms=duration_ms,
        )
    elif report:
        logger.info(
            "Research run completed",
            run_id=str(work.id),
            result_kind=report.kind,
            duration_ms=duration_ms,
            success=True,
        )
    else:
        logger.error(
            "Research run failed",
            run_id=str(work.id),
            status=values["status"],
            code=values["problem"]["code"],
            duration_ms=duration_ms,
        )
