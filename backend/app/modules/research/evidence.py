from uuid import UUID

from app.agent.state import SearchState
from app.core.exceptions import NotFoundError
from app.modules.research.cursors import Cursor
from app.modules.research.schemas import EvidencePage, EvidenceQuery
from app.modules.research.service import InvalidInput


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


def evidence_page(
    index: dict, run_id: UUID, query: EvidenceQuery, owner: str, secret: bytes
) -> EvidencePage:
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

    # All retained rows match every required skill. Additional positive spans
    # are preferences. Preserve ID order for ties and for the default API.
    if query.order == "relevance":
        ids.sort(key=lambda eid: -len(items[eid]["skill_spans"]))

    ordering = "relevance" if query.order == "relevance" else "evidence_id asc"
    cursor = Cursor(secret, ("evidence", owner, str(run_id), query.fact_id, query.set, ordering))

    if query.cursor is not None:
        key = cursor.decode(query.cursor)

        if key not in ids:
            raise InvalidInput("Invalid evidence cursor.")

        ids = ids[ids.index(key) + 1 :]

    page = ids[: query.limit]

    return EvidencePage(
        items=[{**items[key], "calculation": calculation} for key in page],
        next_cursor=cursor.encode(page[-1]) if len(ids) > query.limit else None,
    )
