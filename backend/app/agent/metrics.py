"""Policy v1. Aggregate unique postings, never batch-level statistics."""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from app.agent.analysis import skill_name
from app.agent.pay import Pay, money, observation, quantiles
from app.agent.relevance import contains, key
from app.agent.schemas.analysis import PostingExtraction
from app.agent.schemas.report import (
    Confidence,
    Dimension,
    Fact,
    FactSet,
    Metrics,
    Outlook,
    Rank,
    percentage,
)
from app.agent.schemas.search import Posting, SearchPlan

# Minimum support, assessed records and percent coverage. High first, then Medium.
THRESHOLDS = {
    "volume": ((80, 0, 0), (25, 0, 0)),
    "recent": ((0, 60, 90), (0, 20, 60)),
    "employer": ((10, 0, 90), (3, 0, 60)),
    "disclosure": ((0, 80, 90), (0, 25, 60)),
    "pay": ((30, 0, 40), (10, 0, 15)),
    "skill": ((15, 60, 90), (5, 20, 60)),
}
INTERRUPTIONS = {"PROVIDER_ERROR", "MODEL_ERROR", "STALLED", "BUDGET", "OVERFLOW", "TRUNCATED"}


def confidence(rule: str, support: int, coverage: int, n: int) -> Confidence:
    """Classify fact confidence as High, Medium, or Low against policy thresholds."""
    high, medium = THRESHOLDS[rule]

    def meets(threshold):
        """Check whether support, coverage count, and percentage meet one threshold tuple."""
        count, minimum, percent = threshold

        return support >= count and coverage >= minimum and 100 * coverage >= percent * n

    if meets(high):
        return "High"

    return "Medium" if meets(medium) else "Low"


def outlook(m: Metrics, index: dict[str, Fact], warnings: list[str]) -> Outlook:
    """Derive the deterministic hiring outlook label, basis, and explanation."""
    guards = [
        (m.n < 40, "fewer than 40 eligible adverts"),
        (m.h < 30, "fewer than 30 dated in two weeks"),
        (m.f < 10, "fewer than 10 recent adverts"),
        (m.k * 5 < 4 * m.n, "date coverage below 80%"),
        (m.r * 5 < 4 * m.f, "recent employer coverage below 80%"),
        ("RANKING_UNKNOWN" in warnings, "unknown ordering at the target"),
        ("INCONSISTENT_SCOPE" in warnings, "inconsistent scope"),
        *[(True, code) for code in sorted(INTERRUPTIONS.intersection(warnings))],
    ]
    gaps = [reason for failed, reason in guards if failed]
    label = "Competitive"
    level: Confidence = "Low"

    if gaps:
        reason = "Neutral planning assumption due to " + ", ".join(gaps) + "."
    else:
        if 100 * m.f >= 65 * m.h and 100 * m.j >= 60 * m.r and 4 * m.l <= m.r:
            label = "Hard to fill"
        elif 100 * m.f <= 35 * m.h and 5 * m.j <= 2 * m.r and 5 * m.l >= 2 * m.r:
            label = "Favourable"

        reason = (
            f"{m.f} adverts this week versus {m.h - m.f} previously. "
            f"{m.j} advertisers across {m.r} identified recent ads, largest group {m.l}."
        )

        if all(index[name].confidence != "Low" for name in ("volume", "recent", "pay")):
            level = "Medium"

    if index["pay"].confidence == "Low":
        reason += " Pay guidance is weak."

    return Outlook(
        label=label,
        basis="planning_assumption" if gaps else "proxy",
        confidence=level,
        reason=reason,
        fact_ids=["volume", "recent", "fortnight", "previous", "advertisers", "pay"],
    )


def group_postings(
    plan: SearchPlan,
    posts: dict[str, Posting],
    rows: dict[str, PostingExtraction],
    recent: list[str],
):
    """Group each ad at most once per skill, employer and approved title."""
    employers: dict[str, list[str]] = defaultdict(list)
    advertisers: dict[str, list[str]] = defaultdict(list)
    titles: dict[str, list[str]] = defaultdict(list)
    skills: dict[str, list[str]] = defaultdict(list)
    displays: dict[tuple[str, str], str] = {}
    approved = sorted([plan.role, *plan.variants], key=lambda s: -len(key(s).split()))

    for eid in sorted(posts):
        post = posts[eid]
        employer = post.company_key

        if employer not in ("", "unknown", "n a", "not disclosed", "confidential") and post.company:
            employers[employer].append(eid)
            displays.setdefault(("employer", employer), post.company)

            if eid in recent:
                advertisers[employer].append(eid)

        title = next((t for t in approved if contains(post.title_key, key(t))), None)
        if not title:
            raise ValueError("No approved title")

        titles[key(title)].append(eid)
        displays["title", key(title)] = title

        if eid in rows:
            unique_skills = {
                skill_name(span).casefold(): skill_name(span) for span in rows[eid].skills
            }
            for normalized, name in unique_skills.items():
                displays.setdefault(("skill", normalized), name)
                skills[normalized].append(eid)

    return employers, advertisers, titles, skills, displays


def pay_distribution(
    pay: dict[str, Pay],
    assessed: list[str],
    assessable: list[str],
    snippet: list[str],
    missing: list[str],
):
    """Compute annual pay quartiles and limitation caps across verified observations."""
    values = [p.annual for p in pay.values() if p.annual is not None]
    pay_caps = []

    if len(values) < len(pay):
        pay_caps.extend(snippet)
        if any(eid not in assessed and eid not in assessable for eid in pay):
            pay_caps.extend(missing)

    if any(p.reason == "CONFLICT" for p in pay.values()):
        pay_caps.append("CONFLICT")

    distribution = pay_caps.copy()
    if any(p.factor and p.factor != 1 for p in pay.values()):
        distribution.append("CONVERSION")

    q1 = median = q3 = None

    if values:
        first, middle, last = quantiles(values)
        if last - first > middle * Decimal("0.5"):
            distribution.append("WIDE_IQR")

        if len(values) == 1:
            distribution.append("SINGLETON")

        q1, median, q3 = map(money, (first, middle, last))

    return q1, median, q3, pay_caps, distribution


class Catalogue:
    """Build facts and rankings with their original support and denominator IDs."""

    def __init__(self, n: int, warnings: list[str]):
        """Initialize the fact catalogue with sample size N and shared warning codes."""
        self.n = n
        self.common = sorted(
            (INTERRUPTIONS | {"SHORTFALL", "RANKING_UNKNOWN"}).intersection(warnings)
        )
        self.index: dict[str, Fact] = {}

    def add(
        self,
        name: str,
        dimension: Dimension,
        support: list[str],
        base: list[str],
        coverage: int,
        rule: str,
        calculation: str,
        caps: list[str] | None = None,
        unit: str = "postings",
    ):
        """Record one fact entry with computed confidence and downgrading reason codes."""
        level = confidence(rule, len(support), coverage, self.n)
        applicable = [c for c in self.common if name != "volume" or c != "RANKING_UNKNOWN"]
        reasons = [rule.upper() + "_" + level.upper(), *applicable, *(caps or [])]

        if len(reasons) > 1 and level == "High":
            level = "Medium"

        if {"CONFLICT", "FILTER_SKILL", "MISSING_ANALYSIS"}.intersection(reasons):
            level = "Low"

        self.index[name] = Fact(
            dimension=dimension,
            calculation=calculation,
            unit=unit,
            support_ids=support,
            base_ids=base,
            coverage=coverage,
            confidence=level,
            reasons=reasons,
        )

    def ranked(
        self,
        kind: str,
        groups: dict[str, list[str]],
        displays: dict[tuple[str, str], str],
        base: list[str],
        coverage: int,
        *,
        required: list[str] | None = None,
        limitations: list[str] | None = None,
    ) -> list[Rank]:
        """Rank up to five top groups by frequency, register facts, and return Rank items."""
        ranked = []

        for i, k in enumerate(sorted(groups, key=lambda k: (-len(groups[k]), k))[:5]):
            support = groups[k]
            fact_id = f"{kind}.{i + 1}"

            if kind == "skill":
                # Retain punctuation distinctions even for non-ASCII skills.
                fact_id = "skill." + k.encode().hex() if not k.isalpha() else "skill." + k
                caps = list(limitations or [])
                if any(key(s) == key(k) for s in (required or [])):
                    caps.append("FILTER_SKILL")

                self.add(
                    fact_id,
                    "skills",
                    support,
                    base,
                    coverage,
                    "skill",
                    "distinct mentions",
                    caps,
                )
            else:
                self.add(
                    fact_id,
                    "demand",
                    support,
                    base,
                    coverage,
                    "employer",
                    f"distinct matching {kind}",
                )

            ranked.append(Rank(name=displays[kind, k], count=len(support), fact_id=fact_id))

        return ranked


def calculate(
    plan: SearchPlan,
    posts: dict[str, Posting],
    rows: dict[str, PostingExtraction],
    warnings: list[str],
) -> FactSet:
    """Compute all analytical metrics, ranked dimensions, pay stats, and outlook."""
    ids = sorted(posts)
    assessed = sorted(rows)
    n = len(ids)

    if (
        not assessed
        or not set(assessed) <= posts.keys()
        or any(eid != post.evidence_id or post.exclusions for eid, post in posts.items())
    ):
        raise ValueError("Invalid analytical base")

    ages = {eid: plan.as_of - created for eid in ids if (created := posts[eid].created) is not None}
    known = sorted(ages)
    recent = [eid for eid in known if timedelta() <= ages[eid] <= timedelta(days=7)]
    fortnight = [eid for eid in known if timedelta() <= ages[eid] <= timedelta(days=14)]
    previous = [eid for eid in fortnight if eid not in recent]

    employers, advertisers, titles, skills, displays = group_postings(plan, posts, rows, recent)
    identified = sorted(eid for group in advertisers.values() for eid in group)
    named = sum(map(len, employers.values()))

    pay = {eid: observation(posts[eid], rows.get(eid), plan.currency_decision) for eid in ids}
    disclosed = [eid for eid, p in pay.items() if p.disclosed]
    assessable = [eid for eid, p in pay.items() if p.disclosed or posts[eid].pay_absence_verified]
    comparable = [eid for eid, p in pay.items() if p.annual is not None]

    snippet = sorted({"INCOMPLETE_SNIPPETS", "LOCAL_TRUNCATION"}.intersection(warnings))
    missing = ["MISSING_ANALYSIS"] if len(rows) < n else []
    q1, median, q3, pay_caps, distribution = pay_distribution(
        pay, assessed, assessable, snippet, missing
    )

    unavailable = {}
    if not comparable:
        unavailable["pay"] = "No verified comparable amounts in the selected currency."
    if not known:
        unavailable["recent"] = "No verified dates."
    if not skills:
        unavailable["skills"] = "No supported skill mentions."
    if not named:
        unavailable["employers"] = "No verified employer names."

    catalogue = Catalogue(n, warnings)
    # Reaching the target limits inference, but cannot change the observed count.
    catalogue.add("volume", "demand", ids, ids, n, "volume", "distinct eligible IDs")
    catalogue.add(
        "recent", "demand", recent, known, len(known), "recent", "age <= 7 days, minimum known age"
    )
    catalogue.add("fortnight", "demand", fortnight, known, len(known), "recent", "age <= 14 days")
    catalogue.add("previous", "demand", previous, known, len(known), "recent", "7 < age <= 14 days")
    catalogue.add(
        "advertisers",
        "demand",
        identified,
        recent,
        named,
        "employer",
        "group recent IDs by employer",
    )
    catalogue.add(
        "disclosure",
        "compensation",
        disclosed,
        ids,
        len(assessable),
        "disclosure",
        "verified disclosures / N",
        pay_caps,
    )
    catalogue.add(
        "pay",
        "compensation",
        comparable,
        ids,
        len(comparable),
        "pay",
        "linear quartiles of annual midpoints",
        distribution,
        (plan.currency_decision.selected or "unavailable") + "/year",
    )
    catalogue.add(
        "analysis",
        "skills",
        assessed,
        ids,
        len(assessed),
        "volume",
        "validated rows / N",
        missing + snippet,
    )

    metrics = Metrics(
        n=n,
        a=len(assessed),
        k=len(known),
        f=len(recent),
        h=len(fortnight),
        r=len(identified),
        j=len(advertisers),
        l=max(map(len, advertisers.values()), default=0),
        unknown_dates=n - len(known),
        newest_age_seconds=int(min(ages.values()).total_seconds()) if ages else None,
        missing_employers=n - named,
        distinct_employers=len(employers),
        employers=catalogue.ranked("employer", employers, displays, ids, named),
        titles=catalogue.ranked("title", titles, displays, ids, n),
        skills=catalogue.ranked(
            "skill",
            skills,
            displays,
            assessed,
            len(assessed),
            required=plan.required_skills,
            limitations=snippet + missing,
        ),
        d=len(disclosed),
        c=len(comparable),
        disclosure=percentage(len(disclosed), n),
        currency=plan.currency_decision.selected,
        q1=q1,
        median=median,
        q3=q3,
        unavailable=unavailable,
    )
    return FactSet(
        metrics=metrics,
        index=catalogue.index,
        pay=pay,
        recent_employers=dict(advertisers),
        outlook=outlook(metrics, catalogue.index, warnings),
    )
