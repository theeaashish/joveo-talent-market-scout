from collections.abc import Mapping

import pycountry
import structlog

from app.agent.questions import QUESTIONS, WORK_MODES, is_vague
from app.agent.relevance import canonical_role
from app.agent.relevance import key as normalize
from app.agent.schemas.intake import (
    CurrencyDecision,
    Exchange,
    ExtractedScope,
    HiringRequest,
    Issue,
    ScopeDraft,
    ScopeField,
    Source,
)
from app.agent.state import AgentState

logger = structlog.get_logger(__name__)


def initial_fields(
    request: HiringRequest, data: ExtractedScope, issues: dict[ScopeField, Issue]
) -> tuple[ExtractedScope, dict[ScopeField, Source], dict[ScopeField, str | list[str] | None]]:
    """Reconcile initial request fields against extracted prose and detect conflicts."""
    sources: dict[ScopeField, Source] = {}
    overrides: dict[ScopeField, str | list[str] | None] = {}
    structured = {}

    for field in QUESTIONS:
        prose = getattr(data, field)

        if prose is not None and not request.request_text:
            raise ValueError("Prose supplied for structured-only input")

        if (
            field in ("role", "location")
            and prose
            and prose.casefold() not in (request.request_text or "").casefold()
        ):
            raise ValueError("Ungrounded role or location")

        if field in request.model_fields_set:
            sources[field] = "structured"
            structured[field] = getattr(request, field)
            if (prose is not None and prose != structured[field]) or field in data.prose_conflicts:
                overrides[field] = prose
        elif field in data.prose_conflicts:
            issues[field] = Issue(field=field, reason="conflict")
        elif prose is not None:
            sources[field] = "prose"

    for field in data.incompatible:
        issues[field] = Issue(field=field, reason="conflict")

    return data.model_copy(update=structured), sources, overrides


def apply_answers(
    previous: ScopeDraft,
    exchange: Exchange,
    data: ExtractedScope,
    issues: dict[ScopeField, Issue],
    sources: dict[ScopeField, Source],
) -> ExtractedScope:
    """Apply validated clarification answers to the prior scope without drifting fixed fields."""
    # Only a question's own answer can replace that field. Model drift elsewhere
    # must not erase constraints, including explicit "any" and empty skill lists.
    values = previous.model_dump(include=set(QUESTIONS))
    values["currency"] = previous.currency_decision.requested
    resolved = set()
    asked = {question.field for question in exchange.questions}
    conflicts = asked.intersection(data.incompatible)

    if set(data.incompatible).difference(issues) and not conflicts:
        # A conflict with a fixed constraint requires revising the new answer.
        conflicts = asked

    for question in exchange.questions:
        field = question.field
        answer = exchange.answers[question.id]
        value = getattr(data, field)

        if field in conflicts or field in data.prose_conflicts:
            issues[field] = Issue(field=field, reason="conflict")
            continue

        if is_vague(field, answer):
            continue

        if field == "work_mode" and answer in WORK_MODES:
            value = WORK_MODES[answer]
        elif field == "currency" and pycountry.currencies.get(alpha_3=answer.upper()):
            value = answer.upper()
        elif (
            field == "location"
            and previous.geography == "region"
            and answer.casefold()
            in {f"all of {previous.location}".casefold(), "the whole state", "statewide"}
        ):
            value = previous.location
            values.update(locality=value, country=previous.country, geography="statewide")
        elif field in ("role", "location") and value and value.casefold() not in answer.casefold():
            raise ValueError("Ungrounded clarification")

        if value is None:
            continue

        values[field] = value
        resolved.add(field)
        sources[field] = "clarification"
        del issues[field]

    if "location" not in resolved:
        values.update(
            country=previous.country,
            locality=previous.location
            if previous.geography in ("city", "statewide", "region")
            else None,
            geography=previous.geography,
        )
    elif not data.country and previous.country and previous.geography == "region":
        values["country"] = previous.country

    if "role" not in resolved:
        values.update(candidate_titles=previous.candidate_titles, ambiguous_role=False)

    return data.model_copy(update=values)


def _infer_region_country(place: str, markets: Mapping[str, str | None]) -> str | None:
    """Return the unique supported market code whose subdivision matches place, if unambiguous."""
    target = place.strip().casefold()
    if not target:
        return None
    matches: list[str] = []
    for code in markets:
        subdivisions = pycountry.subdivisions.get(country_code=code) or []
        if any(sub.name.casefold() == target for sub in subdivisions):
            matches.append(code)
    return matches[0] if len(matches) == 1 else None


def resolve_location(
    data: ExtractedScope,
    issues: dict[ScopeField, Issue],
    markets: Mapping[str, str | None] | None = None,
) -> tuple[str | None, str | None]:
    """Normalize location and country codes and record missing, ambiguous, or region issues."""
    place = (data.location or "").strip()
    country = data.country
    locality = (data.locality or "").strip()

    if place.casefold() == "remote":
        issues["location"] = Issue(field="location", reason="missing")

    if locality and locality.casefold() not in place.casefold():
        raise ValueError("Locality does not match effective location")

    if not country and data.geography == "region" and place and markets:
        country = _infer_region_country(place, markets)

    if locality.casefold() in {"bangalore", "bengaluru"}:
        locality = "Bengaluru"
        if country and country != "IN":
            issues["location"] = Issue(field="location", reason="conflict")
        else:
            country = "IN"

    if not place:
        issues.setdefault("location", Issue(field="location", reason="missing"))
    elif data.geography in ("ambiguous", "missing") or not country:
        issues.setdefault("location", Issue(field="location", reason="ambiguous"))
    elif data.geography == "region":
        issues.setdefault("location", Issue(field="location", reason="region"))

    if "location" in issues and issues["location"].reason != "region":
        country = None

    return locality or place or None, country


def explicit_region(place: str, locality: str, country: str) -> str | None:
    """Preserve an explicit city qualifier such as Texas in Austin, Texas, US."""
    parts = {part.strip().casefold() for part in place.split(",")}
    parts.discard(locality.casefold())
    parts.discard(country.casefold())

    for region in pycountry.subdivisions.get(country_code=country) or []:
        if region.name.casefold() in parts or region.code.split("-")[-1].casefold() in parts:
            return region.name

    return None


def resolve_currency(
    requested: str | None,
    native: str | None,
    saved: str | None,
    issues: dict[ScopeField, Issue],
    sources: dict[ScopeField, Source],
) -> CurrencyDecision:
    """Choose the effective currency from request, saved defaults, or market native currency."""
    selected = requested or saved or native

    if "currency" in issues:
        selected = None
    elif not requested:
        sources.pop("currency", None)
        if selected:
            sources["currency"] = "memory" if saved else "native"

    return CurrencyDecision(
        requested=requested,
        native=native,
        selected=selected,
        origin=sources.get("currency"),
        mismatch=bool(selected and native and selected != native),
    )


def resolve(
    state: AgentState, data: ExtractedScope, markets: Mapping[str, str | None]
) -> tuple[ScopeDraft, list[Issue]]:
    """Produce an updated ScopeDraft and ordered list of remaining unresolved issues."""
    issues: dict[ScopeField, Issue] = {issue.field: issue for issue in state.get("issues", [])}
    previous = state.get("scope")
    place = None

    if previous:
        sources = previous.provenance.copy()
        overrides = previous.overrides.copy()
        exchange = state.get("exchanges", [])[-1]
        data = apply_answers(previous, exchange, data, issues, sources)

        for question in exchange.questions:
            field = question.field
            if field == "location":
                place = exchange.answers[question.id]
            if field not in issues and previous.provenance.get(field) == "structured":
                overrides.setdefault(field, getattr(state["request"], field))
    else:
        data, sources, overrides = initial_fields(state["request"], data, issues)
        place = data.location

    role = canonical_role(data.role or "")
    if not role:
        issues.setdefault("role", Issue(field="role", reason="missing"))
    elif data.ambiguous_role or role.casefold() in {
        "engineer",
        "engineers",
        "job",
        "jobs",
        "role",
        "roles",
        "position",
        "positions",
    }:
        issues.setdefault("role", Issue(field="role", reason="ambiguous"))

    # Metro areas are not state-level entries in a provider's location hierarchy.
    market = normalize((data.location or "").partition(",")[0])
    if market in {"sillicon valley", "silicon valley"} and data.country in (None, "US"):
        data = data.model_copy(
            update={
                "location": "Silicon Valley",
                "locality": "Silicon Valley",
                "geography": "ambiguous",
                "country": "US",
            }
        )
    location, country = resolve_location(data, issues, markets)
    currency = resolve_currency(
        data.currency,
        markets.get(country) if country else None,
        state["defaults"].currency,
        issues,
        sources,
    )

    sources.setdefault("work_mode", "default")
    sources.setdefault("required_skills", "default")

    unique: dict[str, str] = {}
    for skill in data.required_skills or []:
        unique.setdefault(skill.strip().casefold(), skill.strip())

    region = previous.region if previous else None
    if place and data.geography == "city" and country and data.locality:
        region = explicit_region(place, data.locality, country)
        if (
            not region
            and previous
            and previous.geography == "region"
            and country == previous.country
        ):
            region = previous.location

    # An unrelated clarification must never replace the original preferences.
    preferred = previous.preferred_skills if previous else data.preferred_skills
    request_text = (state["request"].request_text or "").casefold()
    ranked = {
        normalize(skill): skill.strip()
        for skill in preferred
        if skill.strip().casefold() in request_text and normalize(skill)
    }
    for skill in unique.values():
        ranked.pop(normalize(skill), None)

    scope = ScopeDraft(
        role=role or None,
        candidate_titles=[] if "role" in issues else data.candidate_titles,
        location=location,
        country=country,
        geography=data.geography,
        region=region,
        seniority=(data.seniority or "").strip() or None,
        work_mode=data.work_mode or "any",
        required_skills=list(unique.values()),
        preferred_skills=list(ranked.values()),
        currency_decision=currency,
        provenance=sources,
        overrides=overrides,
    )

    ordered_issues = [issues[key] for key in QUESTIONS if key in issues]
    logger.debug(
        "Scope resolution completed",
        has_previous=previous is not None,
        country=country,
        geography=data.geography,
        issue_fields=[issue.field for issue in ordered_issues],
    )
    return scope, ordered_issues
