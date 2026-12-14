"""One quota window for the whole provider and an independent cumulative run budget."""

import asyncio
import json
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from time import monotonic
from typing import Literal
from zoneinfo import ZoneInfo

import structlog
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.agent.activity import emit
from app.agent.schemas.intake import Contract
from app.providers.llm.gemini import (
    FALLBACK,
    PRIMARY,
    QuotaExceeded,
    SchemaRejected,
    Unavailable,
    usage_metadata,
)

logger = structlog.get_logger(__name__)


class ModelLimits(BaseSettings):
    """Gemini provider rate limits and per-run token/generation budget configuration."""

    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="GEMINI_", extra="ignore", frozen=True
    )
    rpm: int = Field(default=12, ge=1, le=12)
    tpm: int = Field(default=200_000, ge=1, le=200_000)
    rpd: int = Field(default=400, ge=1, le=400)
    daily_used: int = Field(default=0, ge=0)
    recent_unknown: bool = True
    generations: int = Field(default=40, ge=1, le=40)
    input_limit: int = Field(default=20_000, ge=1, le=20_000)
    run_tokens: int = Field(default=800_000, ge=1, le=800_000)
    timeout_seconds: float = Field(default=35, gt=0, le=35)
    active_seconds: float = Field(default=480, gt=10, le=480)


class Call(Contract):
    """Audit record of a single LLM call's outcome, latency, and token usage."""

    stage: str
    model: str
    outcome: Literal["valid", "invalid_output", "transient", "unavailable"]
    quota_exhausted: bool = False
    reserved: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    thinking_tokens: int | None = None
    seconds: float


def encoded(value: object) -> str:
    """Serialize a value to compact UTF-8 JSON without extra whitespace."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def estimate(prompt: list[tuple[str, str]], schema: type[BaseModel]) -> int:
    """Reserve one token per serialized byte, including schema and envelope headroom."""
    return len(encoded([prompt, schema.model_json_schema()]).encode()) + 1024


@dataclass
class Reservation:
    """Mutable token reservation entry tracked in the sliding 60-second window."""

    time: float
    tokens: int


class Limiter:
    """Process-wide async rate limiter enforcing Gemini RPM, TPM, and RPD windows."""

    def __init__(self, limits: ModelLimits, *, clock=monotonic, sleep=asyncio.sleep):
        """Initialize the sliding-window rate limiter with configured limits and clock."""
        self.limits = limits
        self.clock = clock
        self.sleep = sleep
        self.lock = asyncio.Lock()
        self.minute: deque[Reservation] = deque()
        self.day = self.provider_day()
        self.used = limits.daily_used
        self.ready = clock() + (60 if limits.recent_unknown else 0)

    @staticmethod
    def provider_day():
        """Return the current calendar date in the provider's Pacific Time reset zone."""
        return datetime.now(ZoneInfo("America/Los_Angeles")).date()

    async def reserve(
        self, tokens: int, deadline: float, *, call: int | None = None
    ) -> Reservation | None:
        """Wait for and reserve quota capacity before deadline, or return None if impossible."""
        if not 0 < tokens <= min(self.limits.input_limit, self.limits.tpm):
            logger.warning(
                "Gemini request exceeds token reservation limit",
                tokens=tokens,
                input_limit=self.limits.input_limit,
                tpm=self.limits.tpm,
            )
            return None

        while True:
            async with self.lock:
                now = self.clock()

                if self.day != self.provider_day():
                    self.day, self.used = self.provider_day(), 0

                if self.used >= self.limits.rpd or now >= deadline:
                    logger.warning(
                        "Gemini limiter rejected reservation",
                        used_rpd=self.used,
                        rpd_limit=self.limits.rpd,
                        deadline_exceeded=now >= deadline,
                    )
                    return None

                while self.minute and self.minute[0].time + 60 <= now:
                    self.minute.popleft()

                ready = self.ready

                if (
                    len(self.minute) >= self.limits.rpm
                    or sum(r.tokens for r in self.minute) + tokens > self.limits.tpm
                ):
                    ready = max(ready, self.minute[0].time + 60)

                if ready >= deadline:
                    logger.warning(
                        "Gemini quota wait would exceed deadline",
                        wait_seconds=round(max(0.0, ready - now), 2),
                    )
                    return None

                if now >= ready:
                    entry = Reservation(now, tokens)
                    self.minute.append(entry)
                    self.used += 1

                    return entry

            wait_seconds = max(0.0, ready - now)
            logger.debug(
                "Waiting for Gemini rate-limit window",
                call=call,
                wait_seconds=round(wait_seconds, 2),
            )
            if call is not None:
                await emit("quota_wait", call=call, seconds=ready - now)

            await self.sleep(max(0, ready - self.clock()))


@lru_cache(maxsize=1)
def provider_limiter() -> Limiter:
    """Return the singleton process-wide Gemini Limiter instance."""
    return Limiter(ModelLimits())


class Budget:
    """Short-lived node dependency. Only completed attempt records enter the graph."""

    def __init__(
        self,
        limiter: Limiter,
        calls: list[Call],
        deadline: float,
        fallback_verified: bool,
        now: Callable[[], float] = monotonic,
    ):
        """Initialize a run-scoped budget tracker backed by the shared provider limiter."""
        self.limiter = limiter
        self.calls = calls.copy()
        self.schema_rejected = False
        self.deadline = deadline
        self.now = now
        self.fallback_verified = fallback_verified
        self.exhausted = False

    async def generate[T](
        self,
        stage: str,
        tokens: int,
        invoke: Callable[[str, bool], Awaitable[object]],
        validate: Callable[[object], T],
    ) -> T | None:
        """Reserve quota, invoke the model with one repair/fallback retry, and record usage."""
        # A new Budget is constructed for each graph node, including composition.
        if self.calls and self.calls[-1].quota_exhausted:
            self.exhausted = True
            logger.warning("Skipping Gemini call: run quota already exhausted", stage=stage)
            return None
        result = None
        self.exhausted = False
        model = PRIMARY
        correction = False
        limits = self.limiter.limits

        for index in range(2):
            if (
                len(self.calls) >= limits.generations
                or sum(max(c.reserved, c.input_tokens or 0) for c in self.calls) + tokens
                > limits.run_tokens
            ):
                self.exhausted = True
                logger.warning(
                    "Gemini run budget exhausted",
                    stage=stage,
                    calls=len(self.calls),
                    generations_limit=limits.generations,
                )
                return None

            started = self.limiter.clock()
            deadline = started + (self.deadline - self.now())
            call = len(self.calls) + 1
            entry = await self.limiter.reserve(tokens, deadline, call=call)

            if entry is None:
                self.exhausted = True
                logger.warning("Gemini quota reservation unavailable", stage=stage, call=call)
                return None

            if index:
                await emit("model_retry", call=call)

            logger.info(
                "Gemini generation started",
                stage=stage,
                call=call,
                model=model,
                reserved_tokens=tokens,
                repair=correction,
            )
            metadata: dict[str, int] = {}
            token = usage_metadata.set(metadata)
            delay = None

            try:
                async with asyncio.timeout(
                    min(limits.timeout_seconds, deadline - self.limiter.clock())
                ):
                    raw = await invoke(model, correction)
                result = validate(raw)
                outcome = "valid"
            except ValueError:
                outcome = "invalid_output"
            except (Unavailable, TimeoutError) as exc:
                delay = exc.delay if isinstance(exc, Unavailable) else 1
                if isinstance(exc, SchemaRejected):
                    self.schema_rejected = True
                if isinstance(exc, QuotaExceeded):
                    if delay is None:
                        self.limiter.used = limits.rpd
                    self.exhausted = delay is None or index == 1
                outcome = "unavailable" if delay is None else "transient"

                if delay is not None:
                    self.limiter.ready = max(self.limiter.ready, self.limiter.clock() + delay)
            finally:
                usage_metadata.reset(token)

            if metadata.get("input_tokens"):
                entry.tokens = metadata["input_tokens"]

            elapsed_seconds = self.limiter.clock() - started
            self.calls.append(
                Call(
                    stage=stage,
                    model=model,
                    outcome=outcome,
                    reserved=tokens,
                    quota_exhausted=self.exhausted,
                    seconds=elapsed_seconds,
                    **metadata,
                )
            )

            duration_ms = round(elapsed_seconds * 1000, 2)
            if outcome == "valid":
                logger.info(
                    "Gemini generation succeeded",
                    stage=stage,
                    call=call,
                    model=model,
                    outcome=outcome,
                    duration_ms=duration_ms,
                    **metadata,
                    success=True,
                )
                return result

            if outcome == "unavailable":
                logger.error(
                    "Gemini generation unavailable",
                    stage=stage,
                    call=call,
                    model=model,
                    outcome=outcome,
                    duration_ms=duration_ms,
                )
            else:
                logger.warning(
                    "Gemini generation attempt failed",
                    stage=stage,
                    call=call,
                    model=model,
                    outcome=outcome,
                    delay_seconds=delay,
                    duration_ms=duration_ms,
                )

            await emit("model_attempt_failed", call=call, reason=outcome)

            if outcome == "unavailable" or index:
                break

            if outcome == "invalid_output":
                correction = True
                if self.fallback_verified:
                    model = FALLBACK
                    logger.warning(
                        "Falling back to secondary Gemini model",
                        stage=stage,
                        call=call,
                        primary=PRIMARY,
                        fallback=FALLBACK,
                    )

        return None
