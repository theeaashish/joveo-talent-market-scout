from dataclasses import dataclass
from typing import Protocol

from app.agent.schemas.search import Listing, ToolSelection


class JobsError(Exception):
    """Only safe codes cross the provider boundary."""

    def __init__(self, code: str, *, transient: bool = False, retry_after: float | None = None):
        """Initialize a provider error with a safe code and optional retry metadata."""
        super().__init__(code)
        self.code = code
        self.transient = transient
        self.retry_after = retry_after


@dataclass(frozen=True)
class JobsPage:
    """Single page of raw count and sanitized job listings from a provider."""

    raw: int
    rows: list[Listing | None]


class JobsProvider(Protocol):
    """Protocol implemented by external job board search providers."""

    @property
    def name(self) -> str:
        """Return the canonical provider identifier."""
        ...

    async def page(
        self, selection: ToolSelection, page: int, size: int, allowance: int
    ) -> JobsPage:
        """Make one request. Map at most allowance rows, leaving malformed entries null."""
        ...
