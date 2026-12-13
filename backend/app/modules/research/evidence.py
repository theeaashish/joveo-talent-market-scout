from uuid import UUID

from app.agent.state import SearchState
from app.core.exceptions import NotFoundError
from app.modules.research.schemas import EvidencePage, EvidenceQuery
from app.modules.research.service import InvalidInput, digest


def build_index(state: SearchState) -> dict:
    """Build the immutable JSON-serializable evidence and fact index for a completed run."""
    if state["result"].kind == "no_evidence":
        return {"items": {}, "facts": {}}

    facts = state["facts"]
    rows = {key: row for batch in state["outcomes"].values() for key, row in batch.rows.items()}
    items = {}

    for key in state["eligible_ids"]:
        post = state["candidates"][key]
        row = rows.get(key)
        items[key] = {
            **post.model_dump(
                mode="json",
                include={
                    "evidence_id",
                    "provider",
                    "provider_id",
                    "title",
                    "company",
                    "location",
                    "created",
                    "url",
                    "origins",
                    "skill_spans",
                    "salary_min",
                    "salary_max",
                    "salary_currency",
                    "salary_period",
                    "salary_is_predicted",
                    "full_time",
                    "snippet_incomplete",
                },
            ),
            "extraction": row.model_dump(mode="json") if row else None,
            "pay": facts.pay[key].model_dump(mode="json"),
        }

    return {"items": items, "facts": {k: v.model_dump(mode="json") for k, v in facts.index.items()}}


def evidence_page(index: dict, run_id: UUID, query: EvidenceQuery) -> EvidencePage:
    """Slice one cursor-addressed page of evidence items, optionally filtered by fact_id."""
    items = index["items"]
    calculation = None
    ids = sorted(items)

    if query.fact_id:
        fact = index["facts"].get(query.fact_id)
        if fact is None:
            raise NotFoundError("Fact not found.")

        ids = sorted(fact[query.set + "_ids"])
        calculation = {k: v for k, v in fact.items() if k not in ("support_ids", "base_ids")}

    # A retained report is immutable and bounded to 300 rows. Resolve opaque cursors
    # against this exact run and filter without trusting a caller-supplied offset.
    def cursor(key: str) -> str:
        """Compute an opaque SHA-256 cursor tied to run, fact filter, set, and item key."""
        return digest([str(run_id), query.fact_id, query.set, key])

    if query.cursor is not None:
        for position, key in enumerate(ids):
            if cursor(key) == query.cursor:
                ids = ids[position + 1 :]
                break
        else:
            raise InvalidInput("Invalid evidence cursor.")

    page = ids[: query.limit]

    return EvidencePage(
        items=[{**items[key], "calculation": calculation} for key in page],
        next_cursor=cursor(page[-1]) if len(ids) > query.limit else None,
    )
