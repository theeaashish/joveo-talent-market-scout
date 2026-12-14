"""Serial orchestration. All external calls end before deterministic finalization."""

import structlog

from app.agent import report
from app.agent.activity import emit
from app.agent.analysis import analyse_batch, merge_rows
from app.agent.metrics import calculate
from app.agent.prompts import analysis
from app.agent.prompts import report as editorial
from app.agent.schemas.analysis import BatchOutcome, BriefDraft
from app.agent.schemas.intake import RunProblem
from app.agent.state import SearchState
from app.providers.llm.budget import Budget, Limiter, estimate
from app.providers.llm.gemini import Generation

logger = structlog.get_logger(__name__)


def invalid():
    """Return a terminal INVALID_RESULT stop update when reconciliation fails."""
    return dict(
        route="stop",
        problem=RunProblem(
            code="INVALID_RESULT",
            message="Could not reconcile the report with its evidence.",
            recovery="Inspect the saved run before starting new research.",
        ),
    )


def partition(state: SearchState, limiter: Limiter, size: int) -> dict:
    """Partition eligible evidence into token-bounded analysis batches."""
    try:
        batches = analysis.partition(
            state["plan"],
            state["candidates"],
            state["eligible_ids"],
            min(limiter.limits.input_limit, limiter.limits.tpm),
            size,
        )
        logger.info(
            "Partitioned postings for analysis",
            batch_count=len(batches),
            posting_count=len(state["eligible_ids"]),
        )

        return {"batches": batches}
    except ValueError as exc:
        logger.error("Failed to partition postings for analysis", error_type=type(exc).__name__)
        return invalid()


async def analyse(state: SearchState, generate: Generation, budget: Budget) -> dict:
    """Execute serial batch analysis across all partitioned posting batches."""
    outcomes: dict[str, BatchOutcome] = {}

    for batch in state["batches"]:
        if budget.schema_rejected:
            result = BatchOutcome(
                batch_id=batch.batch_id,
                rows={},
                failed=[],
                skipped=batch.ids,
                attempts=0,
                warnings=["ANALYSIS_SCHEMA_REJECTED"],
            )
        else:
            assigned = [state["candidates"][eid] for eid in batch.ids]
            result = await analyse_batch(batch, state["plan"], assigned, generate, budget)
        outcomes[batch.batch_id] = result

        await emit(
            "batch_finished",
            batch=len(outcomes),
            analysed=len(result.rows),
            failed=len(result.failed),
            skipped=len(result.skipped),
        )

    warnings = state["warnings"].copy()
    if budget.schema_rejected:
        warnings.append("ANALYSIS_SCHEMA_REJECTED")
    logger.info(
        "Batch analysis completed",
        batch_count=len(outcomes),
        analysed=sum(len(o.rows) for o in outcomes.values()),
        failed=sum(len(o.failed) for o in outcomes.values()),
        skipped=sum(len(o.skipped) for o in outcomes.values()),
        schema_rejected=budget.schema_rejected,
    )
    return dict(outcomes=outcomes, usage=budget.calls, warnings=warnings)


async def merge(state: SearchState) -> dict:
    """Merge batch analysis outcomes and compute the deterministic FactSet."""
    ids = state["eligible_ids"]
    outcomes = state["outcomes"]
    warnings = state["warnings"].copy()

    if state["stop_reason"] == "TARGET_MET":
        warnings.append("RANKING_UNKNOWN")

    if any(b.truncated for b in state["batches"]):
        warnings.append("LOCAL_TRUNCATION")

    if any(state["candidates"][eid].snippet_incomplete for eid in ids):
        warnings.append("INCOMPLETE_SNIPPETS")

    for o in outcomes.values():
        warnings.extend(o.warnings)

    warnings = list(dict.fromkeys(warnings))

    try:
        rows = merge_rows(ids, state["batches"], outcomes)

        if not rows and "ANALYSIS_SCHEMA_REJECTED" in warnings:
            logger.error("Analysis failed: schema rejected by Gemini")
            return dict(
                warnings=warnings,
                route="stop",
                problem=RunProblem(
                    code="ANALYSIS_FAILED",
                    message="Gemini rejected the job analysis response format.",
                    recovery="The analysis schema needs updating. Changing your search won’t help.",
                ),
            )

        if not rows:
            code = "BUDGET_EXHAUSTED" if "BUDGET_EXHAUSTED" in warnings else "ANALYSIS_FAILED"
            logger.error("Analysis produced no usable rows", code=code)
            return dict(
                warnings=warnings,
                route="stop",
                problem=RunProblem(
                    code=code,
                    message="No postings could be analysed.",
                    recovery="Check model availability and quota before a new search.",
                ),
            )

        if len(rows) < len(ids):
            warnings.append("PARTIAL_ANALYSIS")

        posts = {eid: state["candidates"][eid] for eid in ids}
        await emit("statistics_started")
        facts = calculate(state["plan"], posts, rows, warnings)
        logger.info(
            "Merged analysis rows and calculated statistics",
            analysed_rows=len(rows),
            eligible=len(ids),
            warning_count=len(warnings),
        )

        return dict(facts=facts, warnings=warnings)
    except ValueError as exc:
        logger.error("Failed to merge analysis results", error_type=type(exc).__name__)
        return invalid()


async def compose(state: SearchState, generate: Generation | None, budget: Budget) -> dict:
    """Select brief ordering via LLM or deterministic fallback and render Markdown."""
    warnings = state["warnings"].copy()
    facts = state["facts"]
    choice = None

    if generate:
        choice = await budget.generate(
            "composition",
            estimate(editorial.messages(facts, True), BriefDraft),
            lambda model, repair: generate(editorial.messages(facts, repair), model),
            lambda raw: editorial.validate(facts, raw),
        )

    if not choice:
        await emit("report_fallback")
        warnings.append("DETERMINISTIC_COMPOSITION")

        if budget.exhausted:
            warnings.append("DRAFT_BUDGET_EXHAUSTED")
        logger.warning(
            "Using deterministic report composition fallback",
            budget_exhausted=budget.exhausted,
        )

    try:
        notes = report.notes(state, budget.calls, warnings, not choice)
        result = report.brief(state, facts, choice or editorial.default(facts), notes)
        logger.info(
            "Market brief generated",
            deterministic=not choice,
            warning_count=len(warnings),
            success=bool(choice),
        )

        return dict(
            route="brief",
            result=result,
            markdown=report.markdown(result),
            usage=budget.calls,
            warnings=warnings,
        )
    except ValueError as exc:
        logger.error("Failed to compose market brief", error_type=type(exc).__name__)
        return invalid()


async def no_evidence(state: SearchState) -> dict:
    """Render the terminal NoEvidence report when a completed search yields zero rows."""
    await emit("report_started")

    try:
        result = report.empty(state)
        logger.info("No-evidence report generated", success=True)

        return dict(result=result, markdown=report.markdown(result))
    except ValueError as exc:
        logger.error("Failed to generate no-evidence report", error_type=type(exc).__name__)
        return invalid()
