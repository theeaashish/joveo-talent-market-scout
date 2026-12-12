import asyncio
from collections.abc import Mapping

from app.agent.prompts.intake import VERSION
from app.agent.schemas.intake import (
    CurrencyDecision,
    ExtractedScope,
    HiringRequest,
    Issue,
    PreferenceSnapshot,
    Question,
    RunProblem,
    ScopeDraft,
    ScopeField,
    Source,
)
from app.agent.state import Attempt, IntakeInput
from app.providers.llm.gemini import FALLBACK, PRIMARY, Extractor, Unavailable

QUESTIONS: dict[ScopeField, str] = {
    "role": "Which single role or discipline are you hiring for (for example, civil engineer)?",
    "location": "Which single city and country or wider market should I use?",
    "seniority": "Which seniority level should I use?",
    "work_mode": "Which work mode should I use (remote, hybrid, on-site or any)?",
    "required_skills": "Which skills are mandatory, if any?",
    "currency": "Which currency should I use (for example, INR or USD)?",
}


def resolve(
    request: HiringRequest,
    defaults: PreferenceSnapshot,
    data: ExtractedScope,
    markets: Mapping[str, str | None],
) -> tuple[ScopeDraft, list[Issue]]:
    """Merge structured inputs, extracted prose, and defaults into a scope draft and issues."""
    sources: dict[ScopeField, Source] = {}
    overrides: dict[ScopeField, str | list[str] | None] = {}
    issues: dict[ScopeField, Issue] = {}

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
            if (
                prose is not None and prose != getattr(request, field)
            ) or field in data.prose_conflicts:
                overrides[field] = prose

        elif field in data.prose_conflicts:
            issues[field] = Issue(field=field, reason="conflict")

        elif prose is not None:
            sources[field] = "prose"

    for field in data.incompatible:
        issues[field] = Issue(field=field, reason="conflict")

    role = (request.role or data.role or "").strip()

    if not role:
        issues.setdefault("role", Issue(field="role", reason="missing"))

    elif data.ambiguous_role or role.casefold() in {"engineer", "engineers"}:
        issues.setdefault("role", Issue(field="role", reason="ambiguous"))

    place = (request.location or data.location or "").strip()
    country = data.country
    locality = (data.locality or "").strip()

    if place.casefold() == "remote":
        issues["location"] = Issue(field="location", reason="missing")

    if locality and locality.casefold() not in place.casefold():
        raise ValueError("Locality does not match effective location")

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

    native = markets.get(country) if country else None
    requested = request.currency or data.currency
    selected = requested or defaults.currency or native

    if "currency" in issues:
        selected = None
    elif not requested and selected:
        sources["currency"] = "memory" if defaults.currency else "native"

    sources.setdefault("work_mode", "default")
    sources.setdefault("required_skills", "default")
    skills = (
        request.required_skills if request.required_skills is not None else data.required_skills
    )
    unique: dict[str, str] = {}

    for skill in skills or []:
        unique.setdefault(skill.strip().casefold(), skill.strip())

    scope = ScopeDraft(
        role=role or None,
        candidate_titles=[] if "role" in issues else data.candidate_titles,
        location=locality or place or None,
        country=country,
        geography=data.geography,
        seniority=(request.seniority or data.seniority or "").strip() or None,
        work_mode=request.work_mode or data.work_mode or "any",
        required_skills=list(unique.values()),
        currency_decision=CurrencyDecision(
            requested=requested,
            native=native,
            selected=selected,
            origin=sources.get("currency"),
            mismatch=bool(selected and native and selected != native),
        ),
        provenance=sources,
        overrides=overrides,
    )
    return scope, [issues[key] for key in QUESTIONS if key in issues]


def questions_for(issues: list[Issue], scope: ScopeDraft) -> list[Question]:
    """Build up to two clarification questions for the highest-priority scope issues."""
    questions = []
    for index, issue in enumerate(issues[:2], 1):
        text = QUESTIONS[issue.field]
        if issue.reason == "region":
            text = f"Which city, or should I search all of {scope.location}?"
        questions.append(Question(id=f"q{index}", field=issue.field, text=text))
    return questions


async def intake(
    state: IntakeInput,
    *,
    extract: Extractor,
    markets: Mapping[str, str | None],
    fallback_verified: bool,
) -> dict[str, object]:
    """Execute intake extraction with retries, schema repair, and market support checks."""
    request = HiringRequest.model_validate(state["request"])
    defaults = PreferenceSnapshot.model_validate(state["defaults"])
    attempts: list[Attempt] = []
    model = PRIMARY
    correction = False
    # Reserve the final 10 seconds of B10’s 480-second budget and one full retry.
    latest_retry = asyncio.get_running_loop().time() + 480 - 10 - 35
    for index in range(2):
        try:
            raw = await extract(request, model, correction)
            data = ExtractedScope.model_validate(raw)
            scope, issues = resolve(request, defaults, data, markets)
        except ValueError:
            attempts.append(Attempt(model=model, outcome="invalid_output"))
            correction = True
            if fallback_verified:
                model = FALLBACK
        except Unavailable as exc:
            attempts.append(
                Attempt(model=model, outcome="unavailable" if exc.delay is None else "transient")
            )
            if (
                index
                or exc.delay is None
                or asyncio.get_running_loop().time() + exc.delay > latest_retry
            ):
                break
            await asyncio.sleep(exc.delay)
        else:
            attempts.append(Attempt(model=model, outcome="valid"))
            problem = None
            if scope.country and scope.country not in markets:
                problem = RunProblem(
                    code="UNSUPPORTED_MARKET",
                    message="The requested market is unavailable.",
                    recovery="Choose a supported market.",
                )
            return dict(
                scope=scope,
                issues=issues,
                questions=[] if problem else questions_for(issues, scope),
                problem=problem,
                intake_attempts=attempts,
                prompt_version=VERSION,
            )

    return dict(
        scope=None,
        issues=[],
        questions=[],
        intake_attempts=attempts,
        prompt_version=VERSION,
        problem=RunProblem(
            code="MODEL_UNAVAILABLE",
            message="Could not validate the hiring scope.",
            recovery="Try again later.",
        ),
    )
