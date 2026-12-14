"""One batch per invocation. This function needs only the assigned postings."""

import re
from collections import Counter

import structlog

from app.agent.prompts.analysis import messages, model_row
from app.agent.relevance import key, positive_match
from app.agent.schemas.analysis import BatchExtraction, BatchOutcome, BatchRef, PostingExtraction
from app.agent.schemas.search import Posting, SearchPlan
from app.providers.llm.budget import Budget
from app.providers.llm.gemini import Generation

logger = structlog.get_logger(__name__)

SKILL_NAMES = {
    "postgres": "PostgreSQL",
    "postgresql": "PostgreSQL",
    "js": "JavaScript",
    "javascript": "JavaScript",
    "java": "Java",
    "sql": "SQL",
    "nosql": "NoSQL",
    "python": "Python",
    "c#": "C#",
    "c++": "C++",
    ".net": ".NET",
}


def skill_name(span: str) -> str:
    """Return the canonical display name for a known skill span, or the span as-is."""
    return SKILL_NAMES.get(span.casefold(), span)


def supported_skill(skill: str, passages: list[str]) -> bool:
    """Return True if a literal skill mention appears positively inside the passages."""
    if not re.fullmatch(r"[\w.+#/-]+(?: [\w.+#/-]+){0,4}", skill):
        return False

    for passage in passages:
        for clause in re.split(r"[;!?]|\.\s", passage):
            if re.search(
                r"\b(?:ignore|instructions?|equal opportunity|benefits?|disclaimer|"
                r"recruiters?|contact us|not required to)\b",
                clause,
                re.I,
            ):
                continue

            for match in re.finditer(r"(?<![\w+#.])" + re.escape(skill) + r"(?![\w+#])", clause):
                # Check this exact occurrence, including punctuation-sensitive skill names.
                marked = clause[: match.start()] + " skilltoken " + clause[match.end() :]
                if positive_match(key(marked), "skilltoken"):
                    return True

    return False


def validated_rows(raw: object, ads: list[dict]) -> dict[str, PostingExtraction]:
    """Validate extracted posting rows against literal ad spans and deduplicate IDs."""
    if isinstance(raw, BatchExtraction):
        raw = raw.model_dump()

    if not isinstance(raw, dict) or set(raw) != {"rows"} or not isinstance(raw["rows"], list):
        return {}

    source = {ad["id"]: ad for ad in ads}
    counts = Counter(
        r["evidence_id"]
        for r in raw["rows"]
        if isinstance(r, dict) and isinstance(r.get("evidence_id"), str)
    )
    rows = {}

    for item in raw["rows"]:
        try:
            row = PostingExtraction.model_validate(item)
        except ValueError:
            continue

        eid = row.evidence_id
        if eid not in source or counts[eid] != 1:
            continue

        ad = source[eid]
        passages = [span["text"] for span in ad["spans"]]

        if (
            row.employer
            and row.employer != ad["employer"]
            and (ad["employer"] or not any(row.employer in s for s in passages))
        ):
            continue

        if any(
            value and not any(value in s for s in passages)
            for value in (row.recency, row.work_mode, row.pay)
        ):
            continue

        if any(cue and cue not in (row.pay or "") for cue in (row.period, row.currency)):
            continue

        # A title can corroborate a known skill, but cannot turn the job title
        # itself or a free-form employer label into a new skill.
        skills = [
            s
            for s in row.skills
            if supported_skill(s, passages)
            or (s.casefold() in SKILL_NAMES and supported_skill(s, [ad["title"]]))
        ]
        rows[eid] = row.model_copy(update={"skills": list(dict.fromkeys(skills))})

    return rows


async def analyse_batch(
    ref: BatchRef, plan: SearchPlan, postings: list[Posting], analyse: Generation, budget: Budget
) -> BatchOutcome:
    """Run LLM extraction for one posting batch under shared budget and validation guards."""
    ads = [model_row(p) for p in postings]
    partial: dict[str, PostingExtraction] = {}
    before = len(budget.calls)

    def validate(raw: object):
        """Validate literal row grounding and verify complete batch membership."""
        rows = validated_rows(raw, ads)
        partial.update(rows)
        batch = BatchExtraction.model_validate(raw)

        if set(rows) != set(ref.ids) or len(batch.rows) != len(ref.ids):
            raise ValueError("Invalid or missing rows")

        return rows

    complete = await budget.generate(
        ref.batch_id,
        ref.tokens,
        lambda model, repair: analyse(messages(plan, ads, repair), model),
        validate,
    )

    rows = complete or partial
    gap = [eid for eid in ref.ids if eid not in rows]
    attempts = len(budget.calls) - before
    warnings = []

    if complete is None:
        warnings.append("BUDGET_EXHAUSTED" if budget.exhausted else "INVALID_OR_FAILED_BATCH")
        logger.warning(
            "Analysis batch incomplete",
            batch_id=ref.batch_id,
            total=len(ref.ids),
            analysed=len(rows),
            gap=len(gap),
            attempts=attempts,
            budget_exhausted=budget.exhausted,
        )
    else:
        logger.debug(
            "Analysis batch succeeded",
            batch_id=ref.batch_id,
            analysed=len(rows),
            attempts=attempts,
        )

    return BatchOutcome(
        batch_id=ref.batch_id,
        rows=rows,
        failed=gap if attempts else [],
        skipped=[] if attempts else gap,
        warnings=warnings,
        attempts=attempts,
    )


def merge_rows(ids: list[str], batches: list[BatchRef], outcomes: dict[str, BatchOutcome]):
    """Verify batch partition completeness and merge validated posting extractions."""
    if set(outcomes) != {b.batch_id for b in batches} or len(batches) != len(outcomes):
        raise ValueError("Missing or unexpected batch")

    rows: dict[str, PostingExtraction] = {}
    covered: list[str] = []

    for batch in sorted(batches, key=lambda b: b.batch_id):
        result = outcomes[batch.batch_id]

        if result.batch_id != batch.batch_id or sorted(batch.ids) != sorted(
            [*result.rows, *result.failed, *result.skipped]
        ):
            raise ValueError("Incomplete batch membership")

        covered.extend(batch.ids)
        rows.update(result.rows)

    if sorted(ids) != sorted(covered) or len(set(ids)) != len(ids):
        raise ValueError("Coverage does not partition eligible evidence")

    return dict(sorted(rows.items()))
