"""Policy v1. Only verified units and explicit advert amounts can enter the distribution."""

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

import pycountry

from app.agent.schemas.analysis import PostingExtraction
from app.agent.schemas.intake import Contract, CurrencyDecision
from app.agent.schemas.search import Posting

FACTORS = {"year": 1, "month": 12, "week": 52, "hour": 2080}
PERIODS = {
    "annual": "year",
    "annually": "year",
    "annum": "year",
    "yr": "year",
    "yearly": "year",
    "monthly": "month",
    "weekly": "week",
    "hourly": "hour",
    "hr": "hour",
}
NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,6})?[kK]?"
CURRENCY = r"(?:[A-Z]{3}\b|[$£€₹])"
OFFER = re.compile(
    rf"(?<![\w.,+\-])(?:(?P<unit>{CURRENCY})\s*)?(?P<low>{NUMBER})"
    rf"(?:\s*(?:[-–—]|to)\s*(?P<second>{CURRENCY})?\s*(?P<high>{NUMBER}))?"
    rf"(?:\s*(?P<suffix>{CURRENCY}))?(?!\w|[.,]\d)"
    r"(?:\s*(?:/|per\s+|a\s+)?\s*(?P<period>years?|yr|yearly|annual(?:ly)?|annum|"
    r"months?|monthly|weeks?|weekly|hours?|hr|hourly)\b)?"
)


class Pay(Contract):
    """Evaluated pay observation and annualization result for a single posting."""

    source: Literal["provider", "text", "none"]
    disclosed: bool = False
    low: Decimal | None = None
    high: Decimal | None = None
    currency: str | None = None
    period: str | None = None
    factor: int | None = None
    annual: Decimal | None = None
    reason: str | None = None


def amount(value: str | None) -> Decimal | None:
    """Parse a positive finite numeric pay string (supporting k/K suffix) into Decimal."""
    if not value or not re.fullmatch(NUMBER, value):
        return None

    try:
        number = Decimal(value.rstrip("Kk").replace(",", ""))
        if (
            number.is_finite()
            and 0 < number <= 10**15
            and number.as_tuple().exponent in range(-6, 16)
        ):
            return number * 1000 if value[-1] in "Kk" else number
    except InvalidOperation:
        pass

    return None


def evaluate(
    source: Literal["provider", "text"],
    low: Decimal | None,
    high: Decimal | None,
    currency: str | None,
    period: str | None,
    full_time: bool | None,
    decision: CurrencyDecision,
    reason: str | None = None,
) -> Pay:
    """Validate pay bounds, currency match, and period before annualizing the midpoint."""
    data: dict = dict(source=source, low=low, high=high, currency=currency, period=period)

    if not low and not high:
        return Pay(**data, reason="NO_VERIFIED_AMOUNT")

    if reason:
        return Pay(**data, disclosed=True, reason=reason)

    if not low or not high:
        return Pay(**data, disclosed=True, reason="OPEN_BOUND")

    if low > high:
        return Pay(**data, disclosed=True, reason="REVERSED")

    if currency is None or period is None or period not in FACTORS:
        return Pay(**data, disclosed=True, reason="UNKNOWN_UNIT")

    if currency != decision.selected:
        return Pay(**data, disclosed=True, reason="CURRENCY_MISMATCH")

    if period == "hour" and not full_time:
        return Pay(**data, disclosed=True, reason="HOURS_UNVERIFIED")

    factor = FACTORS[period]

    return Pay(**data, disclosed=True, factor=factor, annual=(low + high) * factor / 2)


def currency_code(symbol: str, decision: CurrencyDecision) -> str | None:
    """Map a currency symbol or ISO code into a verified 3-letter currency code."""
    if symbol == "$":
        return decision.native if decision.native in {"USD", "CAD", "AUD", "NZD"} else None

    if symbol in {"€", "£", "₹"}:
        return {"€": "EUR", "£": "GBP", "₹": "INR"}[symbol]

    return symbol if pycountry.currencies.get(alpha_3=symbol) else None


def text_pay(post: Posting, quote: str, decision: CurrencyDecision) -> Pay | None:
    """Verify a quoted pay snippet directly against surrounding advert text."""
    # Re-read surrounding evidence so a model cannot turn "up to X" into an exact offer.
    text = post.snippet
    if quote not in text:
        return None

    matches = []

    for m in OFFER.finditer(text):
        codes = [v for v in (m["unit"], m["second"], m["suffix"]) if v]
        left = text[max(0, m.start() - 45) : m.start()]
        labelled = re.search(r"\b(?:salary|pay|wages?|compensation)\b[^.\d]*$", left, re.I)

        # A currency and period alone can describe a budget, fee or other benefit.
        # Accept an unlabelled rate only when it is a standalone pay expression.
        right = text[m.end() :]
        standalone = re.fullmatch(
            r"\s*(?:up to|from|at least|starting at)?\s*", left, re.I
        ) and re.fullmatch(
            r"[ ,]*(?:(?:full|part)[ -]time|plus bonus|or .+|/day)?[ .]*", right, re.I
        )
        if not labelled and not (
            standalone and any(c == "$" or currency_code(c, decision) for c in codes)
        ):
            continue
        if re.search(
            r"\b(?:budget|revenue|sales|grant|funding|fees?|allowance|tuition|reimbursement|"
            r"stipend|insurance|expenses?|costs?|turnover|portfolio|benefits?)\b",
            left + " " + re.split(r"[.;]|\bplus\b", right[:32], maxsplit=1)[0],
            re.I,
        ):
            continue

        if not codes and not m["period"]:
            continue

        matches.append((m, codes, left))

    if not matches:
        return None

    m, codes, left = matches[0]

    if m["low"] not in quote or not amount(m["low"]) or (m["high"] and not amount(m["high"])):
        return None

    if re.search(r"\b(?:estimated|predicted|potential|bonus|commission|allowance)\b", left, re.I):
        return None

    currencies = {currency_code(c, decision) for c in codes}
    currency = next(iter(currencies)) if len(currencies) == 1 else None
    period = (m["period"] or "").rstrip("s")
    period = PERIODS.get(period, period) or None
    low = amount(m["low"])
    high = amount(m["high"]) if m["high"] else low
    right = text[m.end() : m.end() + 40]
    reason = None

    if (
        len(matches) > 1
        or len(currencies) > 1
        or re.search(r"^(?:\s*(?:/|per|or)\s*)(?:hour|week|month|year|day)", right, re.I)
        or re.search(r"\b(?:between|at most|as much as|starting at)\b", left, re.I)
        or re.match(r"\s*(?:maximum|minimum|max|min|or|and\s+[$£€₹0-9])\b", right, re.I)
        or re.search(
            r"bonus|commission|equity|\bOTE\b|\+|\d\s*(?:to|[-–—])\s*\D*$", left + right, re.I
        )
        or re.match(r"\s*(?:[-–—]|to\b|or more|and above)", right, re.I)
        or (
            m["high"]
            and m["high"][-1].lower() != m["low"][-1].lower()
            and "k" in (m["high"] + m["low"]).lower()
        )
    ):
        reason = "AMBIGUOUS_PAY"
    elif re.search(r"\b(?:up to|maximum|max|under|less than)\b", left, re.I):
        low = None
    elif re.search(r"\b(?:from|minimum|min|at least|starting|over)\b", left, re.I):
        high = None

    full_time = post.full_time
    if full_time is None:
        full_time = bool(re.search(r"\bfull[- ]time\b", text, re.I))

    if re.search(r"\b(?:part[- ]time|not full[- ]time)\b", text, re.I):
        full_time = False

    return evaluate("text", low, high, currency, period, full_time, decision, reason)


def observation(post: Posting, row: PostingExtraction | None, decision: CurrencyDecision) -> Pay:
    """Reconcile structured provider pay with literal advert text pay into one Pay record."""
    if post.pay_conflict:
        return Pay(source="none", reason="CONFLICT")

    provider = None
    if post.salary_is_predicted is False:
        provider = evaluate(
            "provider",
            amount(post.salary_min),
            amount(post.salary_max),
            post.salary_currency,
            post.salary_period,
            post.full_time,
            decision,
        )

    text = text_pay(post, row.pay, decision) if row and row.pay else None

    if provider and provider.disclosed:
        if text and text.disclosed:
            if (provider.currency and text.currency and provider.currency != text.currency) or (
                provider.annual and text.annual and provider.annual != text.annual
            ):
                return provider.model_copy(update={"annual": None, "reason": "CONFLICT"})

            if provider.period == text.period and (
                (provider.low and text.low and provider.low != text.low)
                or (provider.high and text.high and provider.high != text.high)
            ):
                return provider.model_copy(update={"annual": None, "reason": "CONFLICT"})

            if text.reason in ("REVERSED", "AMBIGUOUS_PAY", "OPEN_BOUND"):
                return provider.model_copy(update={"annual": None, "reason": "CONFLICT"})

            if text.annual and provider.reason in ("UNKNOWN_UNIT", "HOURS_UNVERIFIED"):
                return text

        return provider

    return text or Pay(
        source="none", reason="PREDICTED" if post.salary_is_predicted else "NO_VERIFIED_AMOUNT"
    )


def quantiles(values: list[Decimal]) -> list[Decimal]:
    """Compute linear-interpolated Q1, median, and Q3 quartiles for non-empty Decimals."""
    ordered = sorted(values)
    result = []

    for quarter in (1, 2, 3):
        index, remainder = divmod((len(values) - 1) * quarter, 4)
        value = ordered[index]

        if remainder:
            value += (ordered[index + 1] - value) * remainder / 4

        result.append(value)

    return result


def money(value: Decimal) -> Decimal:
    """Round a Decimal monetary value to two decimal places using half-up rounding."""
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
