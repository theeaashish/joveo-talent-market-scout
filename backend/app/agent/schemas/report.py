"""Private calculation records and public report contracts."""

from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from app.agent.pay import Pay, money, quantiles
from app.agent.relevance import contains, key
from app.agent.schemas.intake import Contract, Exchange, HiringRequest, ScopeDraft
from app.agent.schemas.search import CollectionStats, SearchAttempt, SearchPlan, StopReason
from app.providers.llm.budget import Call

Confidence = Literal["Low", "Medium", "High"]
Dimension = Literal["demand", "compensation", "skills"]
Positive = Annotated[int, Field(gt=0)]


class Rank(Contract):
    """Single ranked entity (employer, title, or skill) linked to its supporting fact."""

    name: str
    count: Positive
    fact_id: str


class Metrics(Contract):
    """Reconciled quantitative summary across all eligible postings."""

    n: Positive
    a: Positive
    k: int
    f: int
    h: int
    r: int
    j: int
    l: int  # noqa: E741 - B6 largest recent employer group
    unknown_dates: int
    newest_age_seconds: int | None
    missing_employers: int
    distinct_employers: int
    employers: list[Rank] = Field(max_length=5)
    titles: list[Rank] = Field(min_length=1, max_length=3)
    skills: list[Rank] = Field(max_length=5)
    d: int
    c: int
    disclosure: Decimal
    currency: str | None
    period: Literal["year"] = "year"
    q1: Decimal | None
    median: Decimal | None
    q3: Decimal | None
    unavailable: dict[str, str]

    @model_validator(mode="after")
    def reconcile(self) -> Self:
        """Validate internal invariants across sample counts, pay bands, and rankings."""
        if not (
            0 <= self.c <= self.d <= self.n
            and self.a <= self.n
            and 0 <= self.j <= self.r <= self.f <= self.h <= self.k <= self.n
            and self.unknown_dates == self.n - self.k
            and (self.newest_age_seconds is None) == (self.k == 0)
            and 0 <= self.l <= self.r
            and 0 <= self.distinct_employers <= self.n - self.missing_employers
            and self.missing_employers >= 0
        ):
            raise ValueError("Invalid sample counts")

        for missing, name in [
            (not self.skills, "skills"),
            (not self.employers, "employers"),
            (not self.k, "recent"),
            (not self.c, "pay"),
        ]:
            if missing != bool(self.unavailable.get(name)):
                raise ValueError("Missing or unexpected reason")

        if self.disclosure != percentage(self.d, self.n):
            raise ValueError("Invalid disclosure")

        if self.c:
            if not (
                self.currency
                and self.q1
                and self.median
                and self.q3
                and 0 < self.q1 <= self.median <= self.q3
            ):
                raise ValueError("Invalid pay distribution")
        elif (
            any(x is not None for x in (self.q1, self.median, self.q3))
            or "pay" not in self.unavailable
        ):
            raise ValueError("Unsupported pay")

        if sum(t.count for t in self.titles) != self.n:
            raise ValueError("Title coverage mismatch")

        for ranks, base, prefix in [
            (self.titles, self.n, "title."),
            (self.skills, self.a, "skill."),
            (self.employers, self.n, "employer."),
        ]:
            if any(a.count < b.count for a, b in zip(ranks, ranks[1:], strict=False)):
                raise ValueError("Unsorted rankings")

            if len({r.fact_id for r in ranks}) != len(ranks):
                raise ValueError("Duplicate rankings")

            for item in ranks:
                if item.count > base or not item.fact_id.startswith(prefix):
                    raise ValueError("Invalid ranking")

        return self

    def counts(self) -> dict[str, tuple[int, int]]:
        """Return (support_count, base_count) tuples keyed by fact ID."""
        result = {
            "volume": (self.n, self.n),
            "recent": (self.f, self.k),
            "disclosure": (self.d, self.n),
            "pay": (self.c, self.n),
            "analysis": (self.a, self.n),
        }

        for rank in [*self.employers, *self.titles, *self.skills]:
            result[rank.fact_id] = (rank.count, self.a if rank in self.skills else self.n)

        return result


def percentage(count: int, base: int) -> Decimal:
    """Compute a percentage rounded to one decimal place using half-up rounding."""
    return (Decimal(100) * count / base).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


class Fact(Contract):
    """Single auditable analytical claim backed by explicit evidence and base IDs."""

    dimension: Dimension
    calculation: str
    unit: str
    support_ids: list[str]
    base_ids: list[str]
    coverage: int
    confidence: Confidence
    reasons: list[str]


class Outlook(Contract):
    """Hiring outlook assessment derived from verified weekly demand and employer spread."""

    label: Literal["Favourable", "Competitive", "Hard to fill"]
    basis: Literal["proxy", "planning_assumption"]
    confidence: Confidence
    reason: str = Field(min_length=1, pattern=r"^[^\r\n]+$")
    fact_ids: list[str]


class FactSet(Contract):
    """Complete reconciled analytical index linking metrics, facts, pay, and outlook."""

    metrics: Metrics
    index: dict[str, Fact]
    pay: dict[str, Pay]
    recent_employers: dict[str, list[str]]
    outlook: Outlook

    @model_validator(mode="after")
    def validate_index(self) -> Self:
        """Verify every fact, weekly count, and pay quartile reconciles with raw evidence."""
        ids = set(self.pay)
        if len(ids) != self.metrics.n:
            raise ValueError("Missing observations")

        for fact in self.index.values():
            support, base = set(fact.support_ids), set(fact.base_ids)
            if not (
                support <= base <= ids
                and len(support) == len(fact.support_ids)
                and len(base) == len(fact.base_ids)
            ):
                raise ValueError("Invalid evidence IDs")

        for name, (support_count, base_count) in self.metrics.counts().items():
            fact = self.index.get(name)
            if not fact or (len(fact.support_ids), len(fact.base_ids)) != (
                support_count,
                base_count,
            ):
                raise ValueError("Unreconciled fact")

        m = self.metrics
        if set(self.outlook.fact_ids) - self.index.keys():
            raise ValueError("Missing proxy evidence")

        for name in ("volume", "analysis", "pay", "disclosure"):
            if set(self.index[name].base_ids) != ids:
                raise ValueError("Unexpected sample")

        for skill in m.skills:
            if self.index[skill.fact_id].base_ids != self.index["analysis"].support_ids:
                raise ValueError("Unexpected skill base")

        recent = set(self.index["recent"].support_ids)
        fortnight = set(self.index["fortnight"].support_ids)
        groups = self.recent_employers
        identified = [eid for group in groups.values() for eid in group]

        if (
            len(fortnight) != m.h
            or not recent <= fortnight
            or set(self.index["previous"].support_ids) != fortnight - recent
            or not set(identified) <= recent
            or sorted(identified) != self.index["advertisers"].support_ids
            or (len(identified), len(groups), max(map(len, groups.values()), default=0))
            != (m.r, m.j, m.l)
        ):
            raise ValueError("Inconsistent weekly evidence")

        amounts = {eid: p.annual for eid, p in self.pay.items() if p.annual is not None}
        disclosed = {eid for eid, p in self.pay.items() if p.disclosed}

        if (
            set(self.index["disclosure"].support_ids) != disclosed
            or set(amounts) != set(self.index["pay"].support_ids)
            or not set(amounts) <= disclosed
            or any(self.pay[eid].currency != m.currency for eid in amounts)
            or (
                amounts
                and list(map(money, quantiles(list(amounts.values())))) != [m.q1, m.median, m.q3]
            )
        ):
            raise ValueError("Unsupported pay distribution")

        return self


class Notes(Contract):
    """Full audit trail of request parameters, search attempts, failures, and LLM usage."""

    request: HiringRequest
    exchanges: list[Exchange]
    plan: SearchPlan
    attempts: list[SearchAttempt] = Field(min_length=1, max_length=3)
    stop_reason: StopReason
    stats: CollectionStats
    n: int
    a: int
    failed: dict[str, list[str]]
    skipped: dict[str, list[str]]
    truncated: list[str]
    incomplete_snippets: list[str]
    ordering: str
    warnings: list[str]
    limitations: list[str]
    usage: list[Call]
    fallback: bool
    versions: dict[str, str]

    @model_validator(mode="after")
    def coverage(self) -> Self:
        """Ensure retained counts equal analysed plus disjoint failed and skipped IDs."""
        missing = [
            eid for group in (self.failed, self.skipped) for ids in group.values() for eid in ids
        ]

        if (
            self.n != self.stats.retained
            or len(missing) != len(set(missing))
            or self.n - self.a != len(missing)
        ):
            raise ValueError("Invalid coverage")

        return self


class Sentence(Contract):
    """Report narrative sentence linked to its backing fact IDs."""

    text: str = Field(min_length=1)
    fact_ids: list[str] = Field(min_length=1)


class Insight(Sentence):
    """Report finding card carrying dimension, confidence, and support counts."""

    id: str
    dimension: Dimension
    confidence: Confidence
    reasons: list[str] = Field(min_length=1)
    support_count: int
    base_count: int


class Recommendations(Contract):
    """Actionable hiring guidance constrained to verified titles, pay bands, and skills."""

    title: str
    band: list[Decimal] | None
    skills: list[str] = Field(max_length=3)
    fact_ids: list[str]
    reasons: list[str]


class Report(Contract):
    """Base contract for terminal research outputs tied to the frozen search scope."""

    schema_version: int
    policy_version: int
    run_id: str
    scope: ScopeDraft
    attribution: str
    as_of: AwareDatetime
    run_notes: Notes

    @model_validator(mode="after")
    def check_scope(self) -> Self:
        """Verify the report scope and timestamp match the frozen SearchPlan."""
        plan = self.run_notes.plan

        if (
            self.as_of != plan.as_of
            or self.scope.currency_decision != plan.currency_decision
            or self.scope.preferred_skills != plan.preferred_skills
            or self.scope.role != plan.role
            or self.scope.location != plan.location
            or self.scope.country != plan.country
        ):
            raise ValueError("Result differs from frozen scope")

        return self


class NoEvidence(Report):
    """Terminal report returned when an exhaustive search yields zero eligible postings."""

    kind: Literal["no_evidence"] = "no_evidence"
    reason: str
    unavailable: list[Dimension]
    next_search: str

    @model_validator(mode="after")
    def empty(self) -> Self:
        """Verify the report corresponds to a completed, unclipped empty search."""
        notes = self.run_notes

        if (
            notes.n
            or notes.a
            or notes.stop_reason not in ("ROUNDS_EXHAUSTED", "SCOPE_EXHAUSTED")
            or not notes.stats.pages
            or notes.stats.skipped
            or set(self.unavailable) != {"demand", "compensation", "skills"}
        ):
            raise ValueError("Expected a completed empty search")

        return self


class MarketBrief(Report):
    """Complete evidence-backed hiring market brief with metrics, outlook, and guidance."""

    kind: Literal["brief"] = "brief"
    summary: list[Sentence] = Field(min_length=2, max_length=3)
    metrics: Metrics
    insights: list[Insight]
    recommendations: Recommendations
    outlook: Outlook

    @model_validator(mode="after")
    def verify(self) -> Self:
        """Verify insights, summary, outlook, and recommendations reconcile with metrics."""
        m = self.metrics
        notes = self.run_notes

        if (m.n, m.a, m.currency) != (notes.n, notes.a, self.scope.currency_decision.selected):
            raise ValueError("Invalid coverage or currency")

        counts = m.counts()
        if {i.dimension for i in self.insights} != {"demand", "compensation", "skills"}:
            raise ValueError("Missing dimension")

        expected_ids = set(counts) - {title.fact_id for title in m.titles}
        if sorted(i.id for i in self.insights) != sorted(expected_ids):
            raise ValueError("Missing or duplicate insight")

        for item in self.insights:
            dimension = (
                "compensation"
                if item.id in ("pay", "disclosure")
                else "skills"
                if item.id == "analysis" or item.id.startswith("skill.")
                else "demand"
            )

            if item.dimension != dimension:
                raise ValueError("Wrong insight dimension")

            if item.fact_ids != [item.id] or counts.get(item.id) != (
                item.support_count,
                item.base_count,
            ):
                raise ValueError("Incorrect insight support")

        for statement in [*self.summary, self.recommendations]:
            if set(statement.fact_ids) - counts.keys():
                raise ValueError("Foreign reference")

        if self.outlook.fact_ids != [
            "volume",
            "recent",
            "fortnight",
            "previous",
            "advertisers",
            "pay",
        ]:
            raise ValueError("Invalid proxy references")

        rec = self.recommendations
        title = next((r for r in m.titles if rec.fact_ids and r.fact_id == rec.fact_ids[0]), None)

        if not title or title.count != m.titles[0].count:
            raise ValueError("Unsupported title")

        level = self.scope.seniority
        name = title.name
        if level and not contains(key(name), key(level)):
            name = f"{level} {name}"

        if rec.title != name or rec.fact_ids != [
            title.fact_id,
            "pay",
            *([s.fact_id for s in m.skills[:3]] or ["analysis"]),
        ]:
            raise ValueError("Invalid recommendation evidence")

        expected = [m.q1, m.q3] if m.c >= 5 and m.q1 != m.q3 else None
        if rec.band != expected or rec.skills != [s.name for s in m.skills[:3]]:
            raise ValueError("Unsupported recommendation")

        return self


Result = Annotated[MarketBrief | NoEvidence, Field(discriminator="kind")]
