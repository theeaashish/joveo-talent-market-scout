"""Build the public JSONB projection while holding the run lock."""

from datetime import UTC, datetime

from app.agent.activity import activity_schema

LIMIT = 128
DETAILS = {
    "page_filtered",
    "fetch_started",
    "batch_finished",
    "quota_wait",
    "model_retry",
    "model_attempt_failed",
    "fetch_retry",
    "fetch_wait",
}


def append(history: list[dict], kind: str, **payload: object) -> list[dict]:
    """Validate and append a deduplicated, size-bounded public activity entry."""
    # Each logical observation occurs once per turn, window/page, batch or model
    # call. Delays and measured counts can change on replay and aren't identities.
    identity = ("turn", "days", "page", "batch", "call")

    for item in reversed(history):
        # A serial batch loop can outlive the detail buffer. Its latest batch
        # is also a high-water mark for earlier, evicted batches.
        if (
            kind == item["kind"] == "batch_finished"
            and item["payload"]["batch"] >= payload["batch"]
        ):
            return history

        if item["kind"] == kind and all(item["payload"].get(k) == payload.get(k) for k in identity):
            return history

    entry = activity_schema.validate_python(
        dict(
            sequence=history[-1]["sequence"] + 1 if history else 1,
            timestamp=datetime.now(UTC),
            kind=kind,
            payload=payload,
        )
    )
    updated = [*history, entry.model_dump(mode="json")]

    if len(updated) > LIMIT:
        # Lifecycle and round counts are bounded by graph policy. Keep the tail
        # even if it is detail so the next sequence always survives truncation.
        oldest = next(i for i, item in enumerate(history) if item["kind"] in DETAILS)
        updated.pop(oldest)

    return updated
