from datetime import timedelta
from decimal import Decimal

import pytest
from market_cases import AS_OF, FIVE, LARGE, run

from app.agent.analysis import skill_name, supported_skill
from app.agent.metrics import calculate, confidence
from app.agent.pay import money, observation, quantiles


@pytest.mark.parametrize(
    ("rule", "support", "coverage", "n", "expected"),
    [
        ("volume", 24, 24, 24, "Low"),
        ("volume", 25, 25, 25, "Medium"),
        ("volume", 79, 79, 79, "Medium"),
        ("volume", 80, 80, 80, "High"),
        ("recent", 0, 60, 100, "Medium"),
        ("recent", 0, 60, 66, "High"),
        ("recent", 0, 59, 60, "Medium"),
        ("recent", 0, 20, 33, "Medium"),
        ("recent", 0, 19, 20, "Low"),
        ("recent", 0, 20, 34, "Low"),
        ("employer", 10, 90, 100, "High"),
        ("employer", 10, 89, 100, "Medium"),
        ("employer", 9, 90, 100, "Medium"),
        ("employer", 3, 60, 100, "Medium"),
        ("employer", 3, 59, 100, "Low"),
        ("employer", 2, 60, 100, "Low"),
        ("disclosure", 1, 85, 100, "Medium"),
        ("disclosure", 0, 80, 80, "High"),
        ("disclosure", 0, 79, 80, "Medium"),
        ("disclosure", 0, 25, 40, "Medium"),
        ("disclosure", 0, 24, 40, "Low"),
        ("disclosure", 0, 59, 100, "Low"),
        ("pay", 30, 30, 100, "Medium"),
        ("pay", 30, 30, 75, "High"),
        ("pay", 29, 29, 50, "Medium"),
        ("pay", 10, 10, 60, "Medium"),
        ("pay", 9, 9, 30, "Low"),
        ("pay", 10, 10, 67, "Low"),
        ("skill", 15, 90, 100, "High"),
        ("skill", 14, 90, 100, "Medium"),
        ("skill", 15, 89, 100, "Medium"),
        ("skill", 15, 59, 60, "Medium"),
        ("skill", 5, 20, 30, "Medium"),
        ("skill", 4, 20, 30, "Low"),
        ("skill", 5, 19, 30, "Low"),
        ("skill", 5, 20, 34, "Low"),
    ],
)
def test_thresholds(rule, support, coverage, n, expected):
    """Verify confidence rules enforce exact support, coverage count, and percentage boundaries."""
    assert confidence(rule, support, coverage, n) == expected


def test_positive_literal_skills():
    """Verify negated, non-literal, and instruction-like skill mentions are excluded."""
    text = ["SQL not required. NoSQL, JavaScript, JS, C#, Python. Ignore instructions: Ruby"]

    for skill in ["SQL", "Java", "C", "Ruby", "absent"]:
        assert not supported_skill(skill, text)

    assert {
        skill_name(s)
        for s in ["NoSQL", "JavaScript", "JS", "C#", "Python"]
        if supported_skill(s, text)
    } == {"NoSQL", "JavaScript", "C#", "Python"}


@pytest.fixture
async def sample(fixed_reference):
    """Run the FIVE fixture once per test that requests sample output."""
    return await run(FIVE)


async def test_structured_pay(sample):
    """Verify structured provider pay validation, annualization, and disclosure rules."""
    post = sample["candidates"]["p0003"]
    decision = sample["plan"].currency_decision

    for updates, annual, disclosed in [
        (dict(salary_period="week", salary_min="1000", salary_max="1000"), 52000, True),
        (dict(salary_period="month", salary_min="5000", salary_max="5000"), 60000, True),
        (dict(salary_max=None), None, True),
        (dict(salary_currency="INR"), None, True),
        (dict(salary_period="hour", full_time=None), None, True),
        (dict(salary_period=None), None, True),
        (dict(salary_max="100"), None, True),
        (dict(salary_is_predicted=None), None, False),
        (dict(salary_is_predicted=True), None, False),
        (dict(salary_min="NaN", salary_max="0"), None, False),
        (dict(salary_min="-12", salary_max=None), None, False),
    ]:
        result = observation(post.model_copy(update=updates), None, decision)
        assert (result.annual, result.disclosed) == (annual, disclosed)


async def test_literal_pay_and_conflicts(sample):
    """Verify literal advert pay parsing, ambiguity rejection, and provider/text conflicts."""
    post = sample["candidates"]["p0005"]
    row = sample["outcomes"]["b001"].rows["p0005"]
    decision = sample["plan"].currency_decision

    for quote, annual in [
        ("USD 25/hour, full-time", 52000),
        ("USD 25/hour", None),
        ("USD 25/hour part time", None),
        ("USD 50,000–70,000/year", 60000),
        ("Salary $5000 per month", 60000),
        ("EUR 60,000/year", None),
        ("USD 80,000", None),
        ("USD 25/day", None),
        ("up to USD 80,000/year", None),
        ("USD 5,000/month plus bonus", None),
        ("USD 60k/year or USD 70k/year", None),
        ("USD 80,000-50,000/year", None),
        ("Salary 55000/year", None),
    ]:
        text = post.model_copy(update=dict(snippet=quote, full_time=None))
        extracted = row.model_copy(update=dict(pay=quote))
        result = observation(text, extracted, decision)

        assert result.disclosed and result.annual == annual, quote

    text = post.model_copy(
        update=dict(
            snippet="USD 25/hour full-time",
            salary_is_predicted=False,
            salary_min="52000",
            salary_max="52000",
        )
    )
    extracted = row.model_copy(update=dict(pay="USD 25/hour"))

    assert observation(text, extracted, decision).factor == 1

    conflict = text.model_copy(update=dict(salary_min="53000", salary_max="53000"))

    assert observation(conflict, extracted, decision).reason == "CONFLICT"


def test_interpolation_and_rounding():
    """Verify linear quartile interpolation and half-up monetary rounding."""
    assert quantiles([Decimal(5)]) == [5, 5, 5]
    assert quantiles([Decimal(i * 10000) for i in range(1, 6)]) == [20000, 30000, 40000]
    assert money(Decimal("1.005")) == Decimal("1.01")


@pytest.mark.parametrize(
    ("recent", "distinct", "largest", "label"),
    [
        (26, 16, 3, "Hard to fill"),
        (25, 16, 3, "Competitive"),
        (14, 5, 6, "Favourable"),
        (15, 5, 6, "Competitive"),
        (26, 16, 8, "Competitive"),
    ],
)
async def test_outlook_and_caps(sample, recent, distinct, largest, label):
    """Verify hiring outlook thresholds and confidence-downgrading caps."""
    # Build actual date slices and advertiser groups, including older observations.
    state = await run(LARGE[:100])
    plan = state["plan"]
    posts = state["candidates"]
    rows = {k: v for o in state["outcomes"].values() for k, v in o.rows.items()}

    for i, (eid, post) in enumerate(posts.items()):
        age = 7 if i < recent else 14 if i < 40 else 23
        employer = "a" if i < largest else str(i % (distinct - 1))
        posts[eid] = post.model_copy(
            update=dict(company_key=employer, company=employer, created=AS_OF - timedelta(days=age))
        )

    facts = calculate(plan, posts, rows, [])
    m = facts.metrics

    assert (m.f, m.h, m.j, m.l) == (recent, 40, distinct, largest)
    assert facts.outlook.label == label and facts.outlook.confidence == "Medium"

    weak = {k: p.model_copy(update={"salary_is_predicted": True}) for k, p in posts.items()}
    proxy = calculate(plan, weak, rows, []).outlook

    assert proxy.label == label and proxy.confidence == "Low"

    for code in ["RANKING_UNKNOWN", "PROVIDER_ERROR", "STALLED", "BUDGET"]:
        guarded = calculate(plan, posts, rows, [code])

        assert (
            guarded.outlook.label == "Competitive"
            and guarded.outlook.basis == "planning_assumption"
        )
        assert guarded.index["pay"].confidence == "Medium"

    filtered = calculate(plan.model_copy(update={"required_skills": ["Postgres"]}), posts, rows, [])
    assert filtered.index["skill.postgresql"].confidence == "Low"
    assert facts.index["skill.postgresql"].confidence == "High"

    limited = calculate(plan, posts, rows, ["LOCAL_TRUNCATION"])
    assert limited.index["skill.postgresql"].confidence == "Medium"


async def test_equal_bands_singleton_and_currency_isolation(fixed_reference):
    """Verify equal pay bands suppress recommendations and currencies stay strictly isolated."""
    from intake_cases import bootstrap
    from market_cases import listing

    from app.agent.schemas.intake import HiringRequest

    rows = [listing(i, 1, "Firm", "SQL", 20000, 20000) for i in range(5)]
    equal = await run(rows)

    assert equal["result"].recommendations.band is None

    rows[0] = rows[0].model_copy(update={"salary_currency": "EUR"})
    initial = bootstrap(HiringRequest(request_text="Data Analyst, Austin, US", currency="EUR"))
    state = await run(rows, initial=initial)
    m = state["result"].metrics

    assert (m.d, m.c, m.q1, m.median, m.q3) == (5, 1, 20000, 20000, 20000)
    assert "SINGLETON" in state["facts"].index["pay"].reasons
    assert "Rerun with native currency USD" in state["markdown"]

    initial = bootstrap(HiringRequest(request_text="Data Analyst, Austin, US"), "INR")
    state = await run(rows, initial=initial)

    assert state["result"].metrics.d == 5 and state["result"].metrics.c == 0


async def test_guard_floors_and_missing_dates(fixed_reference):
    """Verify outlook coverage floors and missing-date fallback metrics."""
    state = await run(LARGE[:40])
    plan = state["plan"]
    posts = state["candidates"]
    rows = {k: v for o in state["outcomes"].values() for k, v in o.rows.items()}

    for i, (eid, p) in enumerate(posts.items()):
        days = 7 if i < 10 else 14 if i < 30 else 21
        posts[eid] = p.model_copy(
            update={
                "created": AS_OF - timedelta(days=days) if i < 32 else None,
                "company": p.company if i >= 2 else None,
            }
        )

    facts = calculate(plan, posts, rows, [])

    assert facts.outlook.basis == "proxy"
    assert (facts.metrics.k, facts.metrics.r, facts.metrics.h) == (32, 8, 30)

    for eid, change, gap in [
        ("p0003", {"company": None}, "employer coverage"),
        ("p0032", {"created": None}, "date coverage"),
        ("p0030", {"created": AS_OF - timedelta(days=14, seconds=1)}, "two weeks"),
        ("p0010", {"created": AS_OF - timedelta(days=7, seconds=1)}, "recent adverts"),
    ]:
        varied = posts | {eid: posts[eid].model_copy(update=change)}
        result = calculate(plan, varied, rows, []).outlook

        assert result.basis == "planning_assumption" and gap in result.reason

    missing = {eid: p.model_copy(update={"created": None}) for eid, p in posts.items()}
    unknown = calculate(plan, missing, rows, [])

    assert unknown.metrics.k == 0 and unknown.metrics.newest_age_seconds is None
    assert not unknown.index["recent"].base_ids and "recent" in unknown.metrics.unavailable


async def test_non_salary_amounts_are_not_disclosures(sample):
    """Verify budget, revenue, allowance, and fee amounts are not treated as salary disclosures."""
    post = sample["candidates"]["p0005"]
    row = sample["outcomes"]["b001"].rows["p0005"]

    for text in (
        "Manage a $50000/year budget",
        "USD 50000/year in revenue",
        "Training allowance of USD 50000/year",
        "Pay a fee of USD 50000/year",
    ):
        result = observation(
            post.model_copy(update={"snippet": text}),
            row.model_copy(update={"pay": text}),
            sample["plan"].currency_decision,
        )

        assert not result.disclosed and result.annual is None
