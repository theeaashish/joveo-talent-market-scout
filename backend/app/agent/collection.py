"""Bounded page loop. A tool call covers exactly one model-selected query."""

import asyncio
import random
from asyncio import sleep
from collections import Counter
from datetime import UTC, datetime
from time import monotonic

import structlog
from langchain_core.tools import tool

from app.agent.activity import emit
from app.agent.evidence import Ledger, digest, identities
from app.agent.schemas.search import (
    FetchResult,
    Origin,
    PageRecord,
    SearchAttempt,
    ToolSelection,
)
from app.agent.state import SearchState
from app.providers.jobs.base import JobsError, JobsPage, JobsProvider

logger = structlog.get_logger(__name__)


def previous_pages(state: SearchState, query: str) -> list[PageRecord]:
    """Return previously recorded pages for the given query across prior attempts."""
    # Country, location and page size are frozen. Days is a local filter only.
    return [
        page
        for attempt in state["attempts"]
        if attempt.selection and attempt.selection.query == query
        for page in attempt.pages
    ]


def available_queries(state: SearchState) -> list[str]:
    """Return approved title queries eligible for selection in the current search."""
    plan = state["plan"]
    remaining = dict.fromkeys([plan.role, *plan.variants])

    for attempt in state["attempts"]:
        if not attempt.selection:
            continue

        query = attempt.selection.query

        # A stalled sequence may resume only at its next cursor, after a date-only loss.
        if attempt.outcome == "zeros" and attempt.pages[-1].date_only:
            continue

        remaining.pop(query, None)

    return list(remaining)


def within_limits(state: SearchState) -> bool:
    """Return True when pages, requests, and processed raw rows remain under plan limits."""
    stats = state["stats"]
    limits = state["plan"].limits

    return (
        stats.pages < limits.max_pages
        and stats.requests < limits.max_requests
        and stats.raw - stats.skipped < limits.max_rows
    )


async def request_page(
    provider: JobsProvider,
    choice: ToolSelection,
    page: int,
    size: int,
    allowance: int,
    deadline: float,
    retry: bool,
    failures: list[str],
) -> JobsPage | None:
    """Fetch one provider page with timeout enforcement and optional single transient retry."""
    for attempt in range(2):
        remaining = deadline - monotonic()
        if remaining <= 0:
            return None

        await emit("fetch_retry" if attempt else "fetch_started", days=choice.days, page=page)

        try:
            async with asyncio.timeout(min(10, deadline - monotonic())):
                return await provider.page(choice, page, size, allowance)
        except TimeoutError:
            error = JobsError("timeout", transient=True)
        except JobsError as exc:
            error = exc

        failures.append(error.code)

        if attempt or not retry or not error.transient:
            logger.error(
                "Job page fetch failed",
                page=page,
                days=choice.days,
                error_code=error.code,
                attempts=attempt + 1,
                transient=error.transient,
            )
            return None

        delay = error.retry_after
        if delay is None:
            # Give an unavailable server more recovery time within the same retry budget.
            delay = random.uniform(2, 4) if error.code == "server" else random.uniform(1, 1.5)

        if monotonic() + delay >= deadline:
            logger.warning(
                "Skipping job page retry due to deadline",
                page=page,
                days=choice.days,
                error_code=error.code,
                delay_seconds=round(delay, 2),
            )
            return None

        logger.warning(
            "Retrying job page fetch after transient error",
            page=page,
            days=choice.days,
            error_code=error.code,
            attempt=attempt + 1,
            delay_seconds=round(delay, 2),
        )

        if delay > 0:
            await emit(
                "fetch_wait",
                days=choice.days,
                page=page,
                seconds=delay,
                reason="rate_limit" if error.code == "rate_limit" else "transient",
            )

        await sleep(delay)

    return None


def inspect_page(
    ledger: Ledger,
    response: JobsPage,
    round_index: int,
    page: int,
    failures: list[str],
) -> PageRecord:
    """Record page listings in the ledger and return per-page yield and loss metrics."""
    retrieved_at = datetime.now(UTC)
    before = len(ledger.eligible)
    inspected = response.rows
    malformed = duplicates = date_only = 0
    losses: Counter[str] = Counter()
    keys = []

    for position, row in enumerate(inspected, start=1):
        if not row or not (identifiers := identities(row)):
            malformed += 1
            continue

        keys.append(identifiers[0])
        origin = Origin(
            round_index=round_index,
            page=page,
            position=position,
            retrieved_at=retrieved_at,
            provider_id=row.provider_id,
        )
        posting, duplicate = ledger.add(row, origin)
        duplicates += int(duplicate)

        if not duplicate:
            losses.update(posting.exclusions)
            date_only += int(posting.exclusions == ["too_old"])

    record = PageRecord(
        page=page,
        requests=len(failures) + 1,
        failures=failures,
        fingerprint=digest(sorted(keys)),
        raw=response.raw,
        skipped=response.raw - len(inspected),
        malformed=malformed,
        duplicates=duplicates,
        gain=len(ledger.eligible) - before,
        date_only=date_only,
        exclusions=dict(losses),
    )
    logger.debug(
        "Inspected fetched job page",
        round_index=round_index,
        page=page,
        raw=record.raw,
        duplicates=record.duplicates,
        malformed=record.malformed,
        gain=record.gain,
        date_only=record.date_only,
        eligible=len(ledger.eligible),
    )
    return record


async def collect(
    provider: JobsProvider, state: SearchState, choice: ToolSelection, deadline: float
) -> FetchResult:
    """Paginate one query under plan budgets and return updated candidates and stats."""
    plan, stats, index = state["plan"], state["stats"], state["round_index"]
    limits = plan.limits
    ledger = Ledger(state["candidates"], plan, choice.days)
    previous = previous_pages(state, choice.query)
    seen = {page.fingerprint for page in previous}
    pages: list[PageRecord] = []
    requests = stats.requests
    rows_left = limits.max_rows - (stats.raw - stats.skipped)
    zeros = 0
    outcome = "budget"

    while (
        stats.pages + len(pages) < limits.max_pages
        and rows_left > 0
        and requests < limits.max_requests
        and monotonic() < deadline
    ):
        cursor = len(previous) + len(pages) + 1
        retries = requests - stats.pages - len(pages)
        failures: list[str] = []

        response = await request_page(
            provider,
            choice,
            cursor,
            limits.page_size,
            min(rows_left, limits.page_size),
            deadline,
            retries < limits.max_retries and requests + 1 < limits.max_requests,
            failures,
        )

        if response is None:
            if failures:
                pages.append(PageRecord(page=cursor, requests=len(failures), failures=failures))
                requests += len(failures)
                outcome = "failure"
            break

        record = inspect_page(ledger, response, index, cursor, failures)

        await emit(
            "page_filtered",
            days=choice.days,
            page=cursor,
            raw=record.raw,
            duplicates=record.duplicates,
            eligible=len(ledger.eligible),
        )

        pages.append(record)
        requests += record.requests
        rows_left -= record.raw - record.skipped

        if response.raw == 0:
            outcome = "exhausted"
            break

        if record.malformed == record.raw - record.skipped:
            pages[-1] = record.model_copy(update={"failures": [*failures, "malformed_page"]})
            outcome = "failure"
            break

        if len(ledger.eligible) >= plan.target:
            outcome = "target"
            break

        if record.fingerprint in seen:
            outcome = "repeated"
            break

        seen.add(record.fingerprint)
        zeros = 0 if record.gain else zeros + 1

        if zeros == 2:
            outcome = "zeros"
            break

    if outcome == "failure":
        await emit("fetch_failed", days=choice.days, page=pages[-1].page)

    attempt = SearchAttempt(
        round_index=index,
        days=choice.days,
        selection=choice,
        pages=pages,
        promoted=state["attempts"][-1].promoted,
        outcome=outcome,
    )
    exclusions: Counter[str] = Counter()
    for record in pages:
        for reason, count in record.exclusions.items():
            exclusions[reason.partition(":")[0]] += count

    logger.info(
        "Query pagination completed",
        exclusions=dict(exclusions),
        round_index=index,
        days=choice.days,
        pages=len(pages),
        requests=requests - stats.requests,
        outcome=outcome,
        eligible=len(ledger.eligible),
    )

    return FetchResult(
        candidates=ledger.rows,
        eligible_ids=sorted(ledger.eligible),
        attempt=attempt,
    )


def search_tool(provider: JobsProvider, state: SearchState, deadline: float):
    """Only the four schema fields are visible to Gemini. State stays in this closure."""

    @tool(args_schema=ToolSelection)
    async def search_jobs(query: str, country: str, where: str, days: int) -> FetchResult:
        """Search job listings for one approved title, ISO country, locality and age in days."""
        choice = ToolSelection(query=query, country=country, where=where, days=days)
        if choice != state.get("selection"):
            raise ValueError("Expected a validated selection")
        return await collect(provider, state, choice, deadline)

    return search_jobs
