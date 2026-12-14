"""Only Python fills quantitative slots. Markdown reads the validated public result."""

import html
import re
from collections import Counter

from app.agent.prompts import analysis, report
from app.agent.relevance import contains, key
from app.agent.schemas.analysis import BriefDraft
from app.agent.schemas.report import (
    FactSet,
    Insight,
    MarketBrief,
    Metrics,
    NoEvidence,
    Notes,
    Recommendations,
    Result,
    Sentence,
)
from app.agent.state import SearchState
from app.providers.llm.budget import Call

ADZUNA = "[The Adzuna API](https://www.adzuna.co.uk/)"


def notes(state: SearchState, usage: list[Call], warnings: list[str], fallback: bool) -> Notes:
    """Assemble run audit notes, methodological caveats, and limitation messages."""
    if state["stop_reason"] is None:
        raise ValueError("Missing search stop")

    outcomes = state.get("outcomes", {})
    limitations = [
        "One provider's dated sample may include reposts and indexing dates.",
        "Advert activity cannot establish candidate scarcity, supply or time to hire.",
        "Disclosure is a lower bound. Missing skill mentions do not rule out requirements.",
        "Pay uses advertised midpoints or exact amounts. No exchange rates are applied.",
    ]
    plan = state["plan"]

    if not state["eligible_ids"]:
        limitations = ["No market conclusions can be drawn from this search."]

    if "SHORTFALL" in warnings:
        limitations.append("The search ended below the requested sample size.")

    if "INCOMPLETE_SNIPPETS" in warnings or "LOCAL_TRUNCATION" in warnings:
        limitations.append("Some descriptions were incomplete. Pay and skills may be omitted.")

    if "RANKING_UNKNOWN" in warnings:
        limitations.append("The provider's ordering may bias a sample cut at the target.")

    if plan.currency_decision.mismatch:
        limitations.append(
            f"Rerun with native currency {plan.currency_decision.native} for local pay."
        )

    if plan.required_skills:
        limitations.append("Required skills are filters. Their frequency reflects selection.")

    if plan.preferred_skills:
        limitations.append(
            "Preferred skills affect job ranking only. They do not exclude listings."
        )

    if facts := state.get("facts"):
        factors = Counter(p.factor for p in facts.pay.values() if p.factor and p.factor != 1)
        for factor, label in [
            (12, "monthly × 12"),
            (52, "weekly × 52"),
            (2080, "full-time hourly × 40 × 52"),
        ]:
            if factor in factors:
                limitations.append(f"Annualised {factors[factor]} offers using {label}.")

        excluded = Counter(p.reason for p in facts.pay.values() if p.reason)
        for reason, count in sorted(excluded.items()):
            limitations.append(f"Pay excluded for {count} adverts ({reason}).")

    return Notes(
        request=state["request"],
        exchanges=state.get("exchanges", []),
        plan=plan,
        attempts=state["attempts"],
        stop_reason=state["stop_reason"],
        stats=state["stats"],
        n=len(state["eligible_ids"]),
        a=sum(len(o.rows) for o in outcomes.values()),
        failed={k: o.failed for k, o in outcomes.items() if o.failed},
        skipped={k: o.skipped for k, o in outcomes.items() if o.skipped},
        truncated=[eid for b in state.get("batches", []) for eid in b.truncated],
        incomplete_snippets=[
            eid for eid in state["eligible_ids"] if state["candidates"][eid].snippet_incomplete
        ],
        warnings=warnings,
        limitations=limitations,
        usage=usage,
        ordering="unverified",
        fallback=fallback,
        versions={
            "scope": state.get("prompt_version", "unknown"),
            "selection": state["selection_prompt_version"],
            "analysis": analysis.VERSION,
            "report": report.VERSION,
            "salary": "v1",
            "aliases": "v1",
        },
    )


def header(state: SearchState, run_notes: Notes) -> dict:
    """Build shared report metadata fields from search state and run notes."""
    plan = state["plan"]

    return dict(
        run_id=state["run_id"],
        schema_version=state["schema_version"],
        policy_version=state["policy_version"],
        scope=state.get("scope"),
        as_of=plan.as_of,
        attribution=ADZUNA if plan.source == "adzuna" else plan.source,
        run_notes=run_notes,
    )


def empty(state: SearchState) -> NoEvidence:
    """Build a NoEvidence report when a completed search yields zero eligible postings."""
    run_notes = notes(state, state.get("usage", []), state["warnings"], False)

    return NoEvidence(
        **header(state, run_notes),
        reason="No eligible adverts in the completed search.",
        unavailable=["demand", "compensation", "skills"],
        next_search="Try a broader approved job title or search a wider location.",
    )


def sentences(m: Metrics) -> dict[str, str]:
    """Render deterministic narrative sentences keyed by fact ID from verified metrics."""
    text = {
        "volume": f"{m.n} unique adverts matched. {m.distinct_employers} distinct employers were "
        f"identified and {m.missing_employers} adverts lacked an employer.",
        "recent": (
            f"{m.f} of {m.k} dated adverts appeared in the last seven days. "
            f"{m.n - m.k} undated, newest age {m.newest_age_seconds} seconds."
            if m.k
            else m.unavailable["recent"]
        ),
        "disclosure": f"{m.d} of {m.n} adverts disclosed pay ({m.disclosure}%).",
        "pay": (
            f"{m.c} comparable annual observations in {m.currency}. "
            f"Median {m.median}, middle half {m.q1}–{m.q3}."
            if m.c
            else m.unavailable["pay"]
        ),
        "analysis": f"Skills assessed for {m.a} of {m.n} adverts. "
        + m.unavailable.get("skills", ""),
    }

    for employer in m.employers:
        text[employer.fact_id] = f"{employer.name} appeared in {employer.count} of {m.n} adverts."

    for skill in m.skills:
        text[skill.fact_id] = f"{skill.name} appeared in {skill.count} of {m.a} analysed adverts."

    return text


def brief(state: SearchState, facts: FactSet, choice: BriefDraft, run_notes: Notes) -> MarketBrief:
    """Assemble the validated MarketBrief payload using deterministic metric slots."""
    plan = state["plan"]
    m = facts.metrics
    skills = {s.fact_id: s for s in m.skills}
    m = m.model_copy(update={"skills": [skills[k] for k in choice.skills]})
    text = sentences(m)
    insights = []

    for name in [choice.lead, *choice.supporting]:
        fact = facts.index[name]
        insights.append(
            Insight(
                id=name,
                dimension=fact.dimension,
                text=text[name],
                fact_ids=[name],
                support_count=len(fact.support_ids),
                base_count=len(fact.base_ids),
                confidence=fact.confidence,
                reasons=fact.reasons,
            )
        )

    title = next(t.name for t in m.titles if t.fact_id == choice.title)
    if plan.seniority and not contains(key(title), key(plan.seniority)):
        title = f"{plan.seniority} {title}"

    band = [m.q1, m.q3] if m.c >= 5 and m.q1 and m.q3 and m.q1 < m.q3 else None
    reasons = []

    if not band:
        reasons.append("Collect more comparable, varied pay evidence before setting a band.")

    if not m.skills:
        reasons.append(m.unavailable["skills"])

    rec = Recommendations(
        title=title,
        band=band,
        skills=[s.name for s in m.skills[:3]],
        fact_ids=[choice.title, "pay", *(choice.skills[:3] or ["analysis"])],
        reasons=reasons,
    )
    location = ", ".join(p for p in [plan.location, plan.region, plan.country] if p)
    summary = [
        Sentence(
            text=f"The search found {m.n} matching {plan.role} adverts in {location} "
            f"over {run_notes.attempts[-1].days} days.",
            fact_ids=["volume"],
        ),
        Sentence(
            text=(
                f"Use {m.currency} {m.q1}–{m.q3} per year as an indicative range."
                if band
                else reasons[0]
            ),
            fact_ids=["pay"],
        ),
    ]

    return MarketBrief(
        **header(state, run_notes),
        metrics=m,
        summary=summary,
        insights=insights,
        outlook=facts.outlook,
        recommendations=rec,
    )


def escape(value: object) -> str:
    """Collapse newlines and escape HTML/Markdown metacharacters in untrusted text."""
    line = " ".join(str(value).splitlines())

    return re.sub(r"([\\*_`~\[\]()|#!])", r"\\\1", html.escape(line, quote=False)).replace(
        "://", "&#58;//"
    )


def markdown(result: Result) -> str:
    """Render a validated MarketBrief or NoEvidence report as escaped Markdown."""
    plan = result.run_notes.plan
    source = ADZUNA if plan.source == "adzuna" else escape(result.attribution)
    lines = [
        f"# {escape(plan.role)} — {escape(plan.location)}, {plan.country}",
        "",
        f"{source} · {result.as_of.isoformat()}",
        "",
    ]

    if isinstance(result, NoEvidence):
        lines.extend(
            [
                result.reason,
                "Unavailable measures include " + ", ".join(result.unavailable) + ".",
                result.next_search,
            ]
        )
    else:
        m = result.metrics
        for sentence in result.summary:
            lines.append(f"{escape(sentence.text)} 〔{', '.join(sentence.fact_ids)}〕")

        lines.extend(["", "## Findings", ""])

        for item in result.insights:
            lines.append(
                f"- **{item.dimension.capitalize()}** · {escape(item.text)} "
                f"({item.support_count} of {item.base_count}, {item.confidence}, "
                f"{', '.join(item.reasons)}) 〔{item.id}〕"
            )

        rec = result.recommendations
        lines.extend(
            [
                "",
                "## Hiring recommendations",
                "",
                f"- Title — {escape(rec.title)}",
                "- Skills — " + (", ".join(map(escape, rec.skills)) or "Insufficient evidence"),
                "- Annual band — "
                + (f"{m.currency} {rec.band[0]}–{rec.band[1]}" if rec.band else "Withheld"),
                *[f"- {escape(s)}" for s in rec.reasons],
                "〔" + ", ".join(rec.fact_ids) + "〕",
            ]
        )
        lines.extend(f"- {escape(t.name)} · {t.count} adverts 〔{t.fact_id}〕" for t in m.titles)

        o = result.outlook
        lines.extend(
            [
                "",
                "## Hiring outlook",
                "",
                f"**{o.label}** · {o.basis} · {o.confidence}",
                o.reason,
                f"Two weeks {m.h}, latest week {m.f}, preceding week {m.h - m.f}. "
                f"Recent named ads {m.r}, distinct employers {m.j}, largest group {m.l}.",
                "〔" + ", ".join(o.fact_ids) + "〕",
            ]
        )

    lines.extend(render_notes(result))

    return "\n".join(lines) + "\n"


def fields(values: dict) -> str:
    """Display a small set of labelled values without Python object representations."""
    parts = []

    for label, value in values.items():
        if isinstance(value, list):
            value = ", ".join(value) or "none"

        display = escape(value if value is not None else "unknown")
        parts.append(f"{escape(label.replace('_', ' '))} = {display}")

    return " · ".join(parts)


def render_notes(result: Result) -> list[str]:
    """Render the run notes audit section as Markdown bullet lines."""
    n = result.run_notes
    plan = n.plan
    scope = result.scope
    criteria = scope.model_dump(exclude={"currency_decision", "overrides", "provenance"})
    lines = [
        "",
        "## Run notes",
        "",
        f"- Run {escape(result.run_id)} · schema {result.schema_version}"
        f" · policy {result.policy_version}",
        f"- Request — {fields(n.request.model_dump(exclude_unset=True))}",
        f"- Scope — {fields(criteria)}",
        f"- Field sources — {fields(scope.provenance)}",
        f"- Currency — {fields(plan.currency_decision.model_dump())}",
        f"- Approved titles — {escape(', '.join([plan.role, *plan.variants]))}",
        f"- Target {plan.target}, eligible {n.n}, analysed {n.a}, stop {n.stop_reason}.",
        f"- Provider ordering {n.ordering}.",
        f"- Collection — {fields(n.stats.model_dump(exclude={'exclusions'}))}",
    ]

    if n.stats.exclusions:
        lines.append(f"- Exclusions (can overlap) — {fields(n.stats.exclusions)}")

    if scope.overrides:
        lines.append(f"- Overridden criteria — {fields(scope.overrides)}")

    for exchange in n.exchanges:
        for q in exchange.questions:
            lines.append(f"- {escape(q.text)} — {escape(exchange.answers[q.id])}")

    for a in n.attempts:
        query = a.selection.query if a.selection else "Local recheck"
        lines.append(
            f"- Round {a.round_index + 1} · {escape(query)} · {a.days} days · "
            f"{len(a.pages)} pages · {a.promoted} promoted · {a.outcome}"
        )

        for page in a.pages:
            if page.failures:
                lines.append(f"  - Page {page.page} — {escape(', '.join(page.failures))}")

    for label, values in [
        ("Failed", n.failed),
        ("Budget skipped", n.skipped),
        ("Truncated", n.truncated),
        ("Provider snippets", n.incomplete_snippets),
    ]:
        if values:
            count = sum(map(len, values.values())) if isinstance(values, dict) else len(values)
            detail = fields(values) if isinstance(values, dict) else ", ".join(values)
            lines.append(f"- {label} ({count}) — {detail}")

    lines.extend(f"- {code}" for code in n.warnings)
    lines.extend(f"- {escape(s)}" for s in n.limitations)
    lines.extend(["", "### Method and model calls", "", f"- Versions — {fields(n.versions)}"])

    if n.fallback:
        lines.append("- Python used the default ordering of verified facts.")

    for call in n.usage:
        lines.append(
            f"- {call.stage} · {call.model} · {call.outcome} · {call.seconds:.2f}s · "
            f"reserved {call.reserved}, input {call.input_tokens}, output {call.output_tokens}, "
            f"thinking {call.thinking_tokens}"
        )

    return lines
