"""Virtual time and mocked generations exercise shared quota and deadline boundaries."""

from unittest.mock import AsyncMock

import pytest
from market_cases import LARGE, run

from app.providers.llm.budget import Budget, Limiter, ModelLimits
from app.providers.llm.gemini import FALLBACK, PRIMARY, Unavailable


class Clock:
    """Virtual monotonic clock for deterministic rate-limiter and retry tests."""

    now = 0.0

    def __call__(self):
        """Return the current virtual time in seconds."""
        return self.now

    async def sleep(self, delay):
        """Advance virtual time by delay seconds."""
        self.now += delay


@pytest.mark.parametrize(("calls", "cost"), [(12, 100), (10, 20000)])
async def test_rolling_windows(calls, cost):
    """Verify sliding 60-second RPM and TPM windows block until expiry and advance clock."""
    clock = Clock()
    quota = Limiter(ModelLimits(recent_unknown=False), clock=clock, sleep=clock.sleep)

    for _ in range(calls):
        assert await quota.reserve(cost, 120)

    assert clock.now == 0
    assert await quota.reserve(cost, 60) is None
    assert await quota.reserve(cost, 61)
    assert clock.now == 60


async def test_daily_headroom_restart_and_lower_limits():
    """Verify RPD exhaustion, cold-start pacing, and strict RPM/TPM validation."""
    clock = Clock()
    quota = Limiter(
        ModelLimits(daily_used=399, recent_unknown=True), clock=clock, sleep=clock.sleep
    )

    assert await quota.reserve(120, 61) and clock.now == 60
    assert await quota.reserve(120, 470) is None

    quota = Limiter(
        ModelLimits(rpm=1, tpm=200, recent_unknown=False), clock=clock, sleep=clock.sleep
    )

    assert await quota.reserve(201, 470) is None
    assert await quota.reserve(10, 470)
    assert await quota.reserve(10, 470) and clock.now == 120

    with pytest.raises(ValueError):
        ModelLimits(rpm=13)


async def test_retry_after_paces_other_operations_and_both_models():
    """Verify Retry-After pacing, model fallback on repair, and token-budget exhaustion."""
    clock = Clock()
    limiter = Limiter(
        ModelLimits(recent_unknown=False, run_tokens=500), clock=clock, sleep=clock.sleep
    )
    budget = Budget(limiter, [], 470, True, clock)
    invoke = AsyncMock(side_effect=[Unavailable(3), "123", "bad", "1"])

    assert await budget.generate("intake", 125, invoke, lambda value: int(str(value))) == 123
    assert clock.now == 3
    assert await budget.generate("selection", 125, invoke, lambda value: int(str(value))) == 1
    assert [a.model for a in budget.calls] == [PRIMARY, PRIMARY, PRIMARY, FALLBACK]
    assert await budget.generate("composition", 1, invoke, lambda value: int(str(value))) is None
    assert limiter.used == 4 and budget.exhausted

    limiter = Limiter(ModelLimits(recent_unknown=False), clock=clock, sleep=clock.sleep)
    budget = Budget(limiter, [], 470, True, clock)
    failed = AsyncMock(side_effect=Unavailable(467))

    assert await budget.generate("b001", 100, failed, lambda value: int(str(value))) is None
    assert await budget.generate("b002", 100, failed, lambda value: int(str(value))) is None
    assert budget.exhausted and failed.await_count == 1


async def test_default_clear_cost_and_run_limit(model_window, fixed_reference):
    """Verify clear-run call counts and the 40-generation per-run limit across batches."""

    def choose(prompt, model):
        """Select a valid BriefDraft from the prompt's fact list."""
        import json

        data = json.loads(prompt[-1][1])
        lead, *supporting = [f["id"] for f in data["facts"]]

        return dict(lead=lead, supporting=supporting, title="title.1", skills=data["skills"])

    state = await run(LARGE[:100], compose=AsyncMock(side_effect=choose))
    assert len(state["usage"]) == model_window.used == 8
    assert not state["result"].run_notes.fallback

    state = await run(LARGE[:100], batch_size=1)
    assert len(state["usage"]) == 40
    assert state["result"].metrics.a == 38
    assert len(state["result"].run_notes.skipped) == 62


def test_gemini_backoff_honors_structured_delay_and_status():
    """Verify retry_delay extracts HTTP Retry-After, protobuf RetryInfo, and rejects 401."""
    import httpx

    from app.providers.llm.gemini import retry_delay

    request = httpx.Request("POST", "https://example.invalid")
    response = httpx.Response(429, headers={"Retry-After": "3"})
    error = httpx.HTTPStatusError("limited", request=request, response=response)

    assert retry_delay(error) == 3

    class QuotaError(Exception):
        """Synthetic HTTP 429 error carrying Google protobuf retryDelay metadata."""

        code = 429
        details = {"error": {"details": [{"retryDelay": "7.25s"}]}}

    assert retry_delay(QuotaError()) == 7.25
    assert (
        retry_delay(httpx.HTTPStatusError("auth", request=request, response=httpx.Response(401)))
        is None
    )


@pytest.mark.parametrize("daily", [True, False])
async def test_quota_stops_remaining_batches_and_composition(model_window, daily):
    """Verify daily vs per-minute quota errors stop remaining batches and composition."""
    from app.providers.llm.gemini import provider_failure

    class Limited(Exception):
        """Synthetic HTTP 429 quota error with daily or per-minute quotaId metadata."""

        code = 429
        details = {"quotaId": "RequestsPerDay" if daily else "RequestsPerMinute"}

    invoke = AsyncMock(side_effect=provider_failure(Limited()))
    calls = []

    for stage in ("b001", "b002", "composition"):
        budget = Budget(model_window, calls, 470, True, model_window.clock)
        assert await budget.generate(stage, 100, invoke, str) is None
        assert budget.exhausted
        calls = budget.calls

    assert invoke.await_count == (1 if daily else 2)

    if daily:
        assert await model_window.reserve(100, 470) is None
