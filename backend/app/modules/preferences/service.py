import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Literal

import structlog
from langgraph.store.postgres.aio import AsyncPostgresStore

from app.agent.schemas.intake import Contract, Currency, PreferenceSnapshot
from app.core.exceptions import AppError

logger = structlog.get_logger(__name__)


class PreferenceUpdate(Contract):
    """Request payload for updating saved market preferences."""

    currency: Currency


class StoredPreference(PreferenceUpdate):
    """Versioned preference record persisted in the LangGraph store."""

    version: Literal[1] = 1
    updated_at: str


class PreferencesUnavailable(AppError):
    """HTTP 503 error raised when the preference store cannot be reached."""

    code = "PREFERENCES_UNAVAILABLE"
    status_code = 503


@asynccontextmanager
async def store_operation() -> AsyncGenerator[None]:
    """Run a bounded preference store operation and translate failures to 503."""
    # Store and validation errors must never look like a successful reset.
    try:
        async with asyncio.timeout(3):
            yield
    except Exception as exc:
        logger.error("Preference store operation failed", error_type=type(exc).__name__)
        raise PreferencesUnavailable("Preferences are temporarily unavailable.") from exc


class Preferences:
    """Per-owner preference repository backed by AsyncPostgresStore."""

    def __init__(self, store: AsyncPostgresStore):
        """Initialize the preference repository with a PostgreSQL store instance."""
        self.store = store

    async def read(self, owner: str) -> PreferenceSnapshot:
        """Load the owner's saved currency preference or return empty defaults."""
        async with store_operation():
            item = await self.store.aget(("users", owner, "preferences"), "market")

            if item is None:
                return PreferenceSnapshot()

            saved = StoredPreference.model_validate(item.value)

            return PreferenceSnapshot(currency=saved.currency)

    async def save(self, owner: str, update: PreferenceUpdate) -> None:
        """Persist the owner's currency preference with an ISO update timestamp."""
        saved = StoredPreference(currency=update.currency, updated_at=datetime.now(UTC).isoformat())

        async with store_operation():
            await self.store.aput(("users", owner, "preferences"), "market", saved.model_dump())

    async def clear(self, owner: str) -> None:
        """Remove any saved currency preference for the owner."""
        async with store_operation():
            await self.store.adelete(("users", owner, "preferences"), "market")
