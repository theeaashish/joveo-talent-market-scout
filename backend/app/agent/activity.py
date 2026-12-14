"""Public observations only. The invocation-local sink never enters graph state."""

from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    Field,
    NonNegativeInt,
    PositiveInt,
    TypeAdapter,
)

from app.agent.schemas.intake import Contract, Name, public_text
from app.agent.schemas.search import StopReason


class Empty(Contract):
    """Empty activity payload for milestones without extra fields."""

    pass


class Turn(Contract):
    """Turn counter payload for intake activity entries."""

    turn: PositiveInt


class ClarificationTurn(Turn):
    """Clarification activity payload including the question count."""

    questions: PositiveInt


class Scope(Contract):
    """Resolved research scope summary emitted before planning begins."""

    role: Name
    location: Name
    country: str = Field(pattern="^[A-Z]{2}$")
    target: PositiveInt


class Window(Contract):
    """Lookback window days shared across search query and fetch activities."""

    days: Literal[30, 45, 60]


class Query(Window):
    """Selected search query parameters emitted before fetching pages."""

    query: Name
    where: Annotated[
        str, Field(max_length=120), AfterValidator(lambda s: public_text(s) if s else s)
    ]
    country: str = Field(pattern="^[A-Z]{2}$")


class Widening(Window):
    """Search window widening activity payload."""

    reason: Literal["below_target"]
    eligible: NonNegativeInt
    promoted: NonNegativeInt


class Page(Window):
    """Page-level search activity payload."""

    page: PositiveInt


class Backoff(Page):
    """Provider retry backoff wait payload."""

    seconds: float = Field(gt=0, allow_inf_nan=False)
    reason: Literal["rate_limit", "transient"]


class SearchSummary(Contract):
    """Aggregate counts and stop reason emitted when search finishes."""

    raw: NonNegativeInt
    duplicates: NonNegativeInt
    eligible: NonNegativeInt
    reason: StopReason
    exclusions: dict[Name, NonNegativeInt] = Field(default_factory=dict, max_length=24)


class FilteredPage(Page):
    """Per-page filtering counts emitted after deduplication and relevance checks."""

    raw: NonNegativeInt
    duplicates: NonNegativeInt
    eligible: NonNegativeInt


class Analysis(Contract):
    """Batch and posting counts emitted at the start of LLM analysis."""

    batches: PositiveInt
    postings: PositiveInt


class Batch(Contract):
    """Completed analysis batch summary counts."""

    batch: PositiveInt
    analysed: NonNegativeInt
    failed: NonNegativeInt
    skipped: NonNegativeInt


class ModelCall(Contract):
    """Call index payload for model retry observations."""

    call: PositiveInt


class ModelFailure(ModelCall):
    """Failed model attempt payload with sanitized failure category."""

    reason: Literal["invalid_output", "unavailable", "transient"]


class Wait(ModelCall):
    """Quota wait payload with delay in seconds."""

    seconds: float = Field(gt=0, allow_inf_nan=False)


class Failure(Contract):
    """Terminal failure activity payload carrying a public error code."""

    code: str = Field(pattern="^[A-Z_]{1,64}$")


class Result(Contract):
    """Terminal completion activity payload carrying the result kind."""

    result_kind: Literal["brief", "no_evidence"]


class Entry[K, P](BaseModel, extra="forbid", frozen=True):
    """Immutable timestamped public activity record."""

    sequence: PositiveInt
    timestamp: AwareDatetime
    kind: K
    payload: P


Activity = Annotated[
    Entry[Literal["intake_started"], Turn]
    | Entry[Literal["clarification_requested", "answers_accepted"], ClarificationTurn]
    | Entry[Literal["scope_resolved"], Scope]
    | Entry[
        Literal["planning_started", "statistics_started", "report_started", "report_fallback"],
        Empty,
    ]
    | Entry[Literal["query_selected"], Query]
    | Entry[Literal["search_broadened"], Widening]
    | Entry[Literal["fetch_started", "fetch_retry", "fetch_failed"], Page]
    | Entry[Literal["fetch_wait"], Backoff]
    | Entry[Literal["page_filtered"], FilteredPage]
    | Entry[Literal["search_finished"], SearchSummary]
    | Entry[Literal["analysis_started"], Analysis]
    | Entry[Literal["batch_finished"], Batch]
    | Entry[Literal["quota_wait"], Wait]
    | Entry[Literal["model_retry"], ModelCall]
    | Entry[Literal["model_attempt_failed"], ModelFailure]
    | Entry[Literal["completed"], Result]
    | Entry[Literal["failed"], Failure],
    Field(discriminator="kind"),
]
activity_schema = TypeAdapter(Activity)

type Observer = Callable[[str, dict], Awaitable[None]]
_observer = ContextVar[Observer | None]("activity_observer", default=None)


@contextmanager
def observing(observer: Observer) -> Generator[None]:
    """Propagate through async nodes and bound tools, isolated per invocation."""
    token = _observer.set(observer)

    try:
        yield
    finally:
        _observer.reset(token)


async def emit(kind: str, **payload: object) -> None:
    """Forward a public observation event to the active invocation observer if present."""
    if observer := _observer.get():
        await observer(kind, payload)
