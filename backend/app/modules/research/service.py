import asyncio
import hashlib
import json
from datetime import UTC, datetime
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.schemas.clarification import Clarification, ClarificationResponse
from app.agent.schemas.intake import HiringRequest, PreferenceSnapshot
from app.core.exceptions import AppError, ConflictError
from app.db.models import ResearchRun
from app.modules.preferences.service import Preferences, PreferencesUnavailable
from app.modules.research.activity import append
from app.modules.research.repository import at_capacity, expired, owned_run

logger = structlog.get_logger(__name__)


def digest(value: object) -> str:
    """Compute a deterministic SHA-256 hex digest of a JSON-serializable payload."""
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


class InvalidInput(AppError):
    """HTTP 422 validation error raised for rejected domain input."""

    code = "VALIDATION_ERROR"
    status_code = 422


class CapacityExceeded(AppError):
    """HTTP 429 error raised when an owner exceeds concurrent or queued run limits."""

    code = "CAPACITY_EXCEEDED"
    status_code = 429


def require_worker(worker: asyncio.Task[None]) -> None:
    """Verify the background worker task is still active, raising 503 otherwise."""
    if worker.done() or worker.cancelling():
        raise AppError(
            "Worker stopped. Restart the service.", status_code=503, code="WORKER_UNAVAILABLE"
        )


async def create_run(
    db: AsyncSession,
    owner: str,
    key: str,
    body: HiringRequest,
    preferences: Preferences,
    worker: asyncio.Task[None],
) -> tuple[ResearchRun, bool]:
    """Create a queued ResearchRun or replay an idempotent existing run for the same key."""
    if body.review_plan:
        raise InvalidInput("Plan review is not enabled. Omit review_plan or set it to false.")

    request = body.model_dump(mode="json")
    fingerprint = digest([request, body.target, body.review_plan])

    async with db.begin():
        existing = await db.scalar(
            select(ResearchRun).where(ResearchRun.owner_id == owner, ResearchRun.create_key == key)
        )

        if existing:
            if expired(existing):
                raise ConflictError("This run has expired. Use a new key.", code="KEY_EXPIRED")

            if existing.request_digest != fingerprint:
                raise ConflictError("Key already used for another request.", code="KEY_CONFLICT")

            logger.info(
                "Research run replayed",
                run_id=str(existing.id),
                status=existing.status,
            )
            return existing, False

        require_worker(worker)

        if await at_capacity(db, owner):
            logger.warning("Research run rejected due to capacity limit")
            raise CapacityExceeded("Wait for open research to finish before starting another run.")

    # Admission is serialized by the caller. Release the DB connection before Store I/O.
    warnings = []

    try:
        defaults = await preferences.read(owner)
    except PreferencesUnavailable:
        defaults = PreferenceSnapshot()
        warnings.append("PREFERENCES_UNAVAILABLE")
        logger.warning("Preferences unavailable during run creation; using defaults")

    async with db.begin():
        require_worker(worker)

        run = ResearchRun(
            owner_id=owner,
            create_key=key,
            request_digest=fingerprint,
            request=request,
            defaults=defaults.model_dump(),
            warnings=warnings,
            action={"kind": "start"},
        )
        db.add(run)

    logger.info(
        "Research run queued",
        run_id=str(run.id),
        target=body.target,
        warning_count=len(warnings),
        success=True,
    )
    return run, True


async def queue_resume(
    db: AsyncSession,
    owner: str,
    run_id: UUID,
    body: ClarificationResponse,
    worker: asyncio.Task[None],
) -> tuple[ResearchRun, bool]:
    """Validate clarification answers, record an idempotent receipt, and queue resume."""
    payload = body.model_dump(mode="json")
    fingerprint = digest(payload)

    async with db.begin():
        run = await owned_run(db, owner, run_id, lock=True)
        receipt = run.receipts.get(body.pause_id)

        if receipt:
            if receipt["digest"] != fingerprint:
                raise ConflictError("This pause was already answered.", code="REPLY_CONFLICT")

            logger.info("Clarification reply replayed", run_id=str(run.id), pause_id=body.pause_id)
            return run, False

        pause = run.pause

        if not pause or pause["payload"]["pause_id"] != body.pause_id:
            raise ConflictError("Refresh the run before answering.", code="STALE_PAUSE")

        try:
            exchange = Clarification.model_validate(pause["payload"]).validate_response(body)
        except ValueError as exc:
            raise InvalidInput("Answer exactly the pending questions with valid choices.") from exc

        require_worker(worker)

        run.receipts = {
            **run.receipts,
            body.pause_id: {"digest": fingerprint, "exchange": exchange.model_dump(mode="json")},
        }
        run.action = {"kind": "resume", "pause": pause, "response": payload}
        run.activities = append(
            run.activities,
            "answers_accepted",
            turn=pause["ordinal"],
            questions=len(exchange.answers),
        )
        run.pause = None
        run.expires_at = None
        run.status = "queued"
        run.queued_at = datetime.now(UTC)

    logger.info(
        "Clarification answers queued for resume",
        run_id=str(run.id),
        turn=pause["ordinal"],
        questions=len(exchange.answers),
        success=True,
    )
    return run, True
