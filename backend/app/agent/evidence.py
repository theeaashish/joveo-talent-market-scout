"""Merge a bounded run-local ledger without mutating a prior checkpoint."""

from collections import Counter
from hashlib import sha256

from app.agent.relevance import evaluate, key
from app.agent.schemas.search import (
    CollectionStats,
    Listing,
    Origin,
    Posting,
    SearchAttempt,
    SearchPlan,
)


def digest(parts: list[str]) -> str:
    """Return a SHA-256 hex digest over null-separated string parts."""
    return sha256("\0".join(parts).encode()).hexdigest()


def identities(row: Listing) -> list[str]:
    """Compute canonical deduplication identity keys for a job listing."""
    keys = []

    if row.provider_id:
        keys.append("id:" + row.provider_id)

    if row.url:
        keys.append("url:" + row.url)

    location = key(row.location) or key(" ".join(row.area))

    if key(row.company) and key(row.title) and location and row.created and row.snippet:
        keys.append(
            "hash:"
            + digest(
                [
                    key(row.company),
                    key(row.title),
                    location,
                    row.created.date().isoformat(),
                    row.snippet,
                ]
            )
        )

    return keys


def merge(first: Posting, row: Listing) -> tuple[Listing, bool]:
    """Merge a duplicate listing into an existing posting and flag any salary conflicts."""
    fields = first.model_dump(include=set(Listing.model_fields))

    for name, value in row.model_dump().items():
        # Keep a usable first match intact if a later copy has conflicting cues.
        if not first.exclusions and name in {"area", "location", "snippet"}:
            continue

        if fields[name] in (None, "", []):
            fields[name] = value

    conflict = first.pay_conflict

    for name in (
        "salary_min",
        "salary_max",
        "salary_is_predicted",
        "salary_currency",
        "salary_period",
        "full_time",
    ):
        old, new = getattr(first, name), getattr(row, name)
        if old is not None and new is not None and old != new:
            conflict = True

    if conflict:
        fields.update(salary_min=None, salary_max=None, salary_is_predicted=None)

    return Listing.model_validate(fields), conflict


class Ledger:
    """One private working copy per tool invocation. Rebuild the index across rounds."""

    def __init__(self, candidates: dict[str, Posting], plan: SearchPlan, days: int):
        """Initialize a run-local ledger copy indexed by existing posting identities."""
        self.rows = candidates.copy()
        self.plan = plan
        self.days = days
        self.index = {
            identity: eid for eid, row in candidates.items() for identity in row.identities
        }
        self.eligible = {eid for eid, row in candidates.items() if not row.exclusions}

    def add(self, row: Listing, origin: Origin) -> tuple[Posting, bool]:
        """Insert or merge a listing, evaluate constraints, and return (posting, is_duplicate)."""
        keys = identities(row)
        match = next((self.index[k] for k in keys if k in self.index), None)
        origins = [origin]
        conflict = False

        if match:
            first = self.rows[match]
            row, conflict = merge(first, row)
            origins = [*first.origins, origin]
            keys = list(dict.fromkeys([*first.identities, *keys, *identities(row)]))

        eid = match or f"p{len(self.rows) + 1:04d}"
        reasons, spans = evaluate(row, self.plan, self.days)

        if not reasons and eid not in self.eligible and len(self.eligible) >= 300:
            reasons.append("overflow")

        if not reasons:
            self.eligible.add(eid)

        posting = Posting(
            **row.model_dump(),
            evidence_id=eid,
            provider=self.plan.source,
            origins=origins,
            identities=keys,
            title_key=key(row.title),
            company_key=key(row.company),
            location_key=key(row.location) or key(" ".join(row.area)),
            exclusions=reasons,
            skill_spans=spans,
            pay_conflict=conflict,
        )
        self.rows[eid] = posting

        for identity in keys:
            self.index[identity] = eid

        return posting, bool(match)

    def promote(self) -> None:
        """Re-evaluate postings previously excluded only for age under the broadened window."""
        for eid, row in self.rows.items():
            if row.exclusions != ["too_old"]:
                continue

            reasons, _ = evaluate(row, self.plan, self.days)
            if not reasons:
                if len(self.eligible) < 300:
                    self.eligible.add(eid)
                else:
                    reasons.append("overflow")

                self.rows[eid] = row.model_copy(update={"exclusions": reasons})


def summarize(rows: dict[str, Posting], attempts: list[SearchAttempt]) -> CollectionStats:
    """Aggregate page request metrics and posting exclusion counts into CollectionStats."""
    pages = [page for attempt in attempts for page in attempt.pages]
    losses = Counter(reason for row in rows.values() for reason in row.exclusions)
    retained = sum(not row.exclusions for row in rows.values())

    return CollectionStats(
        pages=len(pages),
        requests=sum(p.requests for p in pages),
        raw=sum(p.raw for p in pages),
        skipped=sum(p.skipped for p in pages),
        malformed=sum(p.malformed for p in pages),
        duplicates=sum(p.duplicates for p in pages),
        excluded=len(rows) - retained - losses["overflow"],
        overflow=losses["overflow"],
        retained=retained,
        exclusions=dict(losses),
    )
