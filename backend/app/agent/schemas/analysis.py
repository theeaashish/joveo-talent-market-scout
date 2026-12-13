"""Small generation schemas and private, validated outcomes."""

from typing import Annotated, Self

from pydantic import Field, model_validator

from app.agent.schemas.intake import Contract

Span = Annotated[str, Field(min_length=1, max_length=200)]


class PostingExtraction(Contract):
    """Per-posting attributes and literal skill quotes extracted by the LLM."""

    evidence_id: Annotated[str, Field(max_length=40)]
    employer: Span | None
    recency: Span | None
    pay: Span | None
    period: Span | None
    currency: Span | None
    work_mode: Span | None
    skills: list[Annotated[str, Field(min_length=1, max_length=60)]] = Field(max_length=8)


class BatchExtraction(Contract):
    """Structured LLM response wrapper holding extracted posting rows for one batch."""

    rows: list[PostingExtraction] = Field(max_length=20)


class BriefDraft(Contract):
    """LLM-selected ordering of verified fact IDs, title leader, and skill rankings."""

    lead: str
    supporting: list[str] = Field(min_length=2, max_length=20)
    title: str
    skills: list[str] = Field(max_length=5)


class BatchRef(Contract):
    """Descriptor for one token-bounded analysis batch of eligible posting IDs."""

    batch_id: str
    ids: list[str] = Field(min_length=1, max_length=20)
    truncated: list[str]
    tokens: int


class BatchOutcome(Contract):
    """Validated results and failure/skip accounting for one completed analysis batch."""

    batch_id: str
    rows: dict[str, PostingExtraction]
    failed: list[str]
    skipped: list[str]
    warnings: list[str]
    attempts: int

    @model_validator(mode="after")
    def unique(self) -> Self:
        """Ensure row, failed, and skipped IDs are disjoint and match row keys."""
        ids = [*self.rows, *self.failed, *self.skipped]

        if len(set(ids)) != len(ids) or any(k != r.evidence_id for k, r in self.rows.items()):
            raise ValueError("Invalid batch membership")

        return self


def combine(
    left: dict[str, BatchOutcome], right: dict[str, BatchOutcome]
) -> dict[str, BatchOutcome]:
    """Merge batch outcomes deterministically while rejecting conflicting updates."""
    for key, value in right.items():
        if value.batch_id != key or (key in left and value != left[key]):
            raise ValueError("Conflicting batch result")

    return dict(sorted((left | right).items()))
