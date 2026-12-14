"""Bounded search inputs and the private evidence ledger."""

from typing import Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from app.agent.schemas.intake import Contract, Currency, CurrencyDecision, Level, Mode, Name, Skills


class SearchLimits(Contract):
    """Per-run pagination, request, row, and retry bounds."""

    page_size: int = Field(default=20, ge=1, le=50)
    max_pages: int = Field(default=24, ge=1, le=24)
    max_rows: int = Field(default=600, ge=1, le=600)
    max_requests: int = Field(default=1, ge=1, le=26)
    max_retries: int = Field(default=2, ge=0, le=2)


class SearchPlan(Contract):
    """Immutable search specification built from the validated hiring scope."""

    role: Name
    variants: list[Name] = Field(max_length=2)
    country: str = Field(pattern="^[A-Z]{2}$")
    geography: Literal["country", "city", "statewide"]
    location: Name
    region: Name | None = None
    seniority: Level | None
    work_mode: Mode
    required_skills: Skills
    preferred_skills: Skills = Field(default_factory=list)
    currency_decision: CurrencyDecision
    as_of: AwareDatetime
    windows_days: list[int] = Field(default_factory=lambda: [30, 45, 60])
    target: int = Field(ge=1, le=300)
    source: str
    limits: SearchLimits

    @model_validator(mode="after")
    def validate_policy(self) -> Self:
        """Ensure search windows match the fixed 30/45/60-day widening policy."""
        if self.windows_days != [30, 45, 60]:
            raise ValueError("Unexpected search windows")

        return self

    @property
    def where(self) -> str:
        """Return the provider location parameter, or empty string for country-wide search."""
        return "" if self.geography == "country" else self.location


class ToolSelection(Contract):
    """Arguments for one bounded search_jobs tool invocation."""

    query: Name
    country: str
    where: str
    days: int


class Listing(Contract):
    """Provider-independent fields. Missing salary units are deliberately unknown."""

    provider_id: str | None
    url: str | None
    title: str
    company: str | None
    location: str | None
    area: list[str]
    created: AwareDatetime | None
    snippet: str
    salary_min: str | None
    salary_max: str | None
    salary_is_predicted: bool | None
    # Populated only by adapters with independently verified field semantics.
    salary_currency: Currency | None = None
    salary_period: Literal["year", "month", "week", "hour"] | None = None
    full_time: bool | None = None
    pay_absence_verified: bool = False
    snippet_incomplete: bool = False
    source_cut: bool = False


class Origin(Contract):
    """Provenance record locating where and when a listing was observed."""

    round_index: int
    page: int
    position: int
    retrieved_at: AwareDatetime
    provider_id: str | None


class Posting(Listing):
    """Normalized, deduplicated job posting tracked in the evidence ledger."""

    evidence_id: str
    provider: str
    origins: list[Origin]
    title_key: str
    company_key: str
    location_key: str
    identities: list[str]
    pay_conflict: bool = False
    skill_spans: dict[str, str]
    exclusions: list[str]


class PageRecord(Contract):
    """Audit metrics for one requested provider page."""

    page: int
    requests: int
    failures: list[str]
    fingerprint: str | None = None
    raw: int = 0
    skipped: int = 0
    malformed: int = 0
    duplicates: int = 0
    gain: int = 0
    date_only: int = 0
    exclusions: dict[str, int] = Field(default_factory=dict)


StopReason = Literal[
    "TARGET_MET",
    "ROUNDS_EXHAUSTED",
    "SCOPE_EXHAUSTED",
    "STALLED",
    "BUDGET",
    "PROVIDER_ERROR",
    "MODEL_ERROR",
]


class SearchAttempt(Contract):
    """Record of one search round attempt, selected query, pages, and outcome."""

    round_index: int
    days: int
    promoted: int
    selection: ToolSelection | None
    pages: list[PageRecord]
    outcome: Literal["target", "exhausted", "zeros", "repeated", "budget", "failure", "local"]


class FetchResult(Contract):
    """Validated output of a collect invocation updating candidates and attempt history."""

    candidates: dict[str, Posting] = Field(max_length=600)
    eligible_ids: list[str] = Field(max_length=300)
    attempt: SearchAttempt

    @model_validator(mode="after")
    def check_membership(self) -> Self:
        """Verify eligible_ids exactly matches candidates with no exclusions."""
        eligible = sorted(eid for eid, row in self.candidates.items() if not row.exclusions)
        if eligible != self.eligible_ids:
            raise ValueError("Inconsistent retained evidence")

        return self


class CollectionStats(Contract):
    """Aggregate disposition counters reconciled against total raw rows."""

    pages: int = 0
    requests: int = 0
    raw: int = 0
    skipped: int = 0
    malformed: int = 0
    duplicates: int = 0
    excluded: int = 0
    overflow: int = 0
    retained: int = 0
    exclusions: dict[str, int] = Field(default_factory=dict)

    @model_validator(mode="after")
    def reconcile(self) -> Self:
        """Ensure raw row counts equal the sum of all mutually exclusive dispositions."""
        if self.raw != (
            self.skipped
            + self.malformed
            + self.duplicates
            + self.excluded
            + self.overflow
            + self.retained
        ):
            raise ValueError("Collection dispositions do not reconcile")

        return self
