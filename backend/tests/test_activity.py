"""Activity persistence and native snapshot projection with offline providers."""

import json
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from ag_ui.core import ActivitySnapshotEvent
from market_cases import FIVE
from pydantic import ValidationError
from test_budget import Clock
from test_runs import OTHER, ROOT, create, wait_for
from test_runs import server as server

from app.agent.activity import observing
from app.modules.research import stream
from app.modules.research.activity import LIMIT, append
from app.providers.jobs.base import JobsError, JobsPage
from app.providers.llm.budget import Budget, Limiter, ModelLimits
from app.providers.llm.gemini import Unavailable


def test_bounded_history_and_replay():
    """Verify activity deduplication, payload validation, and bounded history eviction."""
    history = append([], "intake_started", turn=1)
    history = append(history, "clarification_requested", turn=1, questions=2)
    history = append(history, "answers_accepted", turn=1, questions=2)
    history = append(history, "intake_started", turn=2)

    assert append(history, "intake_started", turn=1) is history

    with pytest.raises(ValidationError):
        append(history, "report_started", prompt="private")

    with pytest.raises(ValidationError):
        append(history, "page_filtered", days=30, page=1, raw=1, duplicates=0, eligible=-1)

    for batch in range(1, 301):
        history = append(history, "batch_finished", batch=batch, analysed=1, failed=0, skipped=0)

    assert append(history, "batch_finished", batch=1, analysed=1, failed=0, skipped=0) is history

    history = append(history, "completed", result_kind="brief")

    assert len(history) == LIMIT
    assert [a["sequence"] for a in history] == [1, 2, 3, 4, *range(306 - (LIMIT - 4), 306)]
    assert len(json.dumps(history).encode()) < 65536


async def test_model_retry_wait():
    """Verify transient model errors emit attempt failure, quota wait, and retry activities."""
    clock = Clock()
    budget = Budget(
        Limiter(ModelLimits(recent_unknown=False), clock=clock, sleep=clock.sleep),
        [],
        470,
        False,
        clock,
    )
    observer = AsyncMock()

    with observing(observer):
        result = await budget.generate(
            "intake", 10, AsyncMock(side_effect=[Unavailable(3), "ok"]), str
        )

    assert result == "ok"
    assert [call.args for call in observer.await_args_list] == [
        ("model_attempt_failed", {"call": 1, "reason": "transient"}),
        ("quota_wait", {"call": 2, "seconds": 3}),
        ("model_retry", {"call": 2}),
    ]


async def test_activity_only_poll_and_reconnect(monkeypatch):
    """Verify SSE emits replaced ACTIVITY_SNAPSHOT updates and replays latest on reconnect."""
    run_id = uuid4()
    request = Mock()
    request.app.state.worker.done.return_value = False
    request.is_disconnected = AsyncMock(return_value=False)
    running = dict(status="running", stage="analysis", result_kind=None, clarification=None)

    first = append([], "analysis_started", batches=2, postings=3)
    both = append(first, "batch_finished", batch=1, analysed=2, failed=0, skipped=0)
    both = append(both, "batch_finished", batch=2, analysed=1, failed=0, skipped=0)
    done = append(both, "failed", code="INVALID_RESULT")
    terminal = ("execution", running | dict(status="failed", error_code="INVALID_RESULT"), done)

    monkeypatch.setattr(stream, "POLL_SECONDS", 0)
    monkeypatch.setattr(
        stream,
        "snapshot",
        AsyncMock(
            side_effect=[
                ("execution", running, first),
                ("execution", running, both),
                terminal,
                terminal,
            ]
        ),
    )

    async def read():
        """Consume the SSE response body and return parsed ACTIVITY_SNAPSHOT events."""
        response = await stream.observe(request, "owner", run_id)
        frames = [json.loads(str(chunk)[6:]) async for chunk in response.body_iterator]

        assert frames[-1]["type"] == "RUN_ERROR"

        return [
            ActivitySnapshotEvent.model_validate(frame)
            for frame in frames
            if frame["type"] == "ACTIVITY_SNAPSHOT"
        ]

    snapshots = await read()

    assert [s.content["activities"] for s in snapshots] == [first, both, done]
    assert all(s.replace and s.message_id == f"research-activity-{run_id}" for s in snapshots)
    assert await read() == snapshots[-1:]


async def test_retry_and_filtered_counts(server):
    """Verify persisted run activities capture provider retries, page counts, and stages."""
    launch, _, jobs = server
    jobs.page.side_effect = [
        JobsError("private", transient=True, retry_after=0),
        JobsPage(6, [*FIVE, FIVE[0]]),
        JobsPage(0, []),
    ]

    async with launch() as (client, _):
        path = (await create(client)).headers["Location"]
        run = await wait_for(client, path)

        assert (await client.get(path, headers=OTHER)).status_code == 404
        assert "activities" not in (await client.get(ROOT)).json()["items"][0]

        items = run["activities"]

        assert "private" not in json.dumps(items)
        assert [i["sequence"] for i in items] == list(range(1, len(items) + 1))
        assert [i["kind"] for i in items] == [
            "intake_started",
            "scope_resolved",
            "planning_started",
            "query_selected",
            "fetch_started",
            "fetch_retry",
            "page_filtered",
            "fetch_started",
            "page_filtered",
            "search_finished",
            "analysis_started",
            "batch_finished",
            "statistics_started",
            "report_started",
            "report_fallback",
            "completed",
        ]

        choice = jobs.page.await_args_list[0].args[0]

        assert items[3]["payload"] == choice.model_dump()
        assert items[6]["payload"] == dict(days=30, page=1, raw=6, duplicates=1, eligible=5)
        assert items[9]["payload"] == dict(
            raw=6, duplicates=1, eligible=5, reason="SCOPE_EXHAUSTED", exclusions={}
        )
        assert items[11]["payload"] == dict(batch=1, analysed=5, failed=0, skipped=0)


async def test_stale_action_cannot_publish(test_engine, monkeypatch):
    """Verify a stale action cannot mutate stage or activities of a newer run lock."""
    from sqlalchemy import delete
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.agent.activity import emit
    from app.db.models import ResearchRun
    from app.modules.research import execution

    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    run = ResearchRun(
        owner_id="stale",
        create_key="key",
        request={},
        request_digest="digest",
        defaults={},
        status="running",
        action={"kind": "resume"},
    )

    async with sessions.begin() as db:
        db.add(run)

    async def late_worker(graph, work, observe):
        """Attempt stage and activity writes before aborting as a stale invocation."""
        await observe("search")
        await emit("intake_started", turn=1)
        raise AssertionError("Stale action continued")

    monkeypatch.setattr(execution, "invoke", late_worker)

    try:
        stale = ResearchRun(id=run.id, action={"kind": "start"})
        await execution.execute(sessions, Mock(), stale, 1)

        async with sessions() as db:
            current = await db.get(ResearchRun, run.id)

            assert current and current.stage == "intake" and current.status == "running"
            assert current.activities == []
    finally:
        async with sessions.begin() as db:
            await db.execute(delete(ResearchRun).where(ResearchRun.id == run.id))
