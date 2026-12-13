import asyncio
import json
from unittest.mock import AsyncMock
from uuid import UUID

from langchain_core.runnables import RunnableConfig
from sqlalchemy import func, select, update
from test_runs import AUSTIN, BODY, OTHER, ROOT, TEXAS, create, wait_for
from test_runs import server as server

from app.agent.checkpoints import open_checkpointer
from app.core.config import get_settings
from app.db.models import ResearchReport, ResearchRun
from app.modules.research.retention import cleanup

PREF = "/api/v1/preferences"


async def test_memory_restart_override_and_forget(server):
    """Verify saved currency preferences survive restarts, allow request overrides, and clear."""
    launch, _, _ = server

    async with launch() as (client, _):
        assert (await client.get(PREF, headers={"Authorization": ""})).status_code == 401

        for body in [{"currency": "inr"}, {"currency": None}, {"currency": "USD", "owner": "b"}]:
            assert (await client.put(PREF, json=body)).status_code == 422

        assert (await client.put(PREF, json={"currency": "INR"})).json() == {"currency": "INR"}

    async with launch() as (client, _):
        assert (await client.get(PREF, headers=OTHER)).json() == {"currency": None}

        path = (await create(client)).headers["Location"]
        override = (await create(client, "override", BODY | {"currency": "EUR"})).headers[
            "Location"
        ]
        assert (await client.get(PREF)).json() == {"currency": "INR"}

        for _ in range(2):
            assert (await client.delete(PREF)).status_code == 204

        for url, origin, selected in [
            (path, "memory", "INR"),
            (override, "structured", "EUR"),
            ((await create(client, "new")).headers["Location"], "native", "USD"),
        ]:
            run = await wait_for(client, url)
            decision = run["resolved_scope"]["currency_decision"]
            assert (decision["origin"], decision["selected"]) == (origin, selected)

        assert (await create(client)).status_code == 200
        assert (await client.get(PREF)).json() == {"currency": None}


async def test_store_outage(server, monkeypatch):
    """Verify store outages fail preference endpoints with 503 and warn during run creation."""
    launch, _, _ = server

    async with launch() as (client, app):
        with monkeypatch.context() as patch:
            for method in ("aget", "aput", "adelete"):
                patch.setattr(
                    type(app.state.preferences.store),
                    method,
                    AsyncMock(side_effect=RuntimeError("private")),
                )

            for response in [
                await client.get(PREF),
                await client.put(PREF, json={"currency": "USD"}),
                await client.delete(PREF),
            ]:
                assert response.status_code == 503 and "private" not in response.text

            run = await wait_for(client, (await create(client)).headers["Location"])
            assert "PREFERENCES_UNAVAILABLE" in run["warnings"]


async def test_history_and_cursor_context(server):
    """Verify keyset pagination, owner isolation, and cursor context validation on history."""
    launch, _, _ = server

    async with launch() as (client, app):
        ids = []

        for i in range(3):
            path = (await create(client, str(i))).headers["Location"]
            ids.append((await wait_for(client, path))["id"])

        async with app.state.db_session_factory.begin() as db:
            await db.execute(
                update(ResearchRun).where(ResearchRun.owner_id == "a").values(created_at=func.now())
            )

        assert (await client.get(ROOT, headers=OTHER)).json()["items"] == []

        first = (await client.get(ROOT + "?limit=1")).json()
        token = first["next_cursor"]
        second = (await client.get(ROOT, params={"cursor": token})).json()
        items = first["items"] + second["items"]

        assert [row["id"] for row in items] == sorted(ids, reverse=True)
        assert second["next_cursor"] is None
        assert all(row["role"] and row["location"] and "request" not in row for row in items)

        for bad in ["", "bad!", token + "=", token[:-1] + ("A" if token[-1] != "A" else "B")]:
            assert (await client.get(ROOT, params={"cursor": bad})).status_code == 422

        assert (await client.get(ROOT + "?cursor=" + token, headers=OTHER)).status_code == 422
        assert (await client.get(ROOT + "?status=completed&cursor=" + token)).status_code == 422

        evidence = f"{ROOT}/{ids[0]}/evidence"
        assert (await client.get(evidence + "?cursor=" + token)).status_code == 422

        other = (await client.get(evidence + "?limit=1")).json()["next_cursor"]
        assert (await client.get(f"{ROOT}/{ids[1]}/evidence?cursor=" + other)).status_code == 422
        assert (await client.get(evidence + "?cursor=" + other + "a")).status_code == 422


def events(response):
    """Parse SSE data payloads after asserting stream headers and secret-free output."""
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-store"
    assert "checkpoint" not in response.text and "request_text" not in response.text

    return [
        json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
    ]


async def test_interrupt_reconnect_and_finish(server, monkeypatch):
    """Verify SSE interrupt delivery, idempotent reconnect, resume, and final success events."""
    launch, extract, _ = server
    monkeypatch.setattr("app.modules.research.stream.POLL_SECONDS", 0.02)
    extract.side_effect = [TEXAS, AUSTIN | {"location": "Austin"}]

    async with launch() as (client, _):
        path = (await create(client, body={"request_text": "Engineer, Texas"})).headers["Location"]
        url = path + "/stream"

        assert (await client.get(url, headers=OTHER)).status_code == 404
        assert (await client.get(url, headers={"Authorization": ""})).status_code == 401

        async with asyncio.timeout(10):
            paused = events(await client.get(url))
            again = events(await client.get(url))

            assert paused[0] == again[0] and paused[-3:] == again[-3:]
            assert [e["type"] for e in again] == [
                "RUN_STARTED",
                "ACTIVITY_SNAPSHOT",
                "STATE_SNAPSHOT",
                "CUSTOM",
                "RUN_FINISHED",
            ]

            initial = again[1]["content"]["activities"]
            assert [a["kind"] for a in initial] == ["intake_started", "clarification_requested"]
            pause = again[2]["snapshot"]["clarification"]
            outcome = again[-1]["outcome"]
            assert (
                outcome["type"] == "interrupt"
                and outcome["interrupts"][0]["id"] == pause["pause_id"]
            )

            reply = dict(
                kind="clarification",
                pause_id=pause["pause_id"],
                answers=dict(q1="Data Analyst", q2="Austin"),
            )
            assert (await client.post(path + "/resume", json=reply)).status_code == 202

            done = events(await client.get(url))
            latest = [e for e in done if e["type"] == "ACTIVITY_SNAPSHOT"][-1]
            items = latest["content"]["activities"]

            assert latest["messageId"] == again[1]["messageId"]
            assert items == (await client.get(path)).json()["activities"]
            assert items[:2] == initial
            assert [a["kind"] for a in items[2:4]] == ["answers_accepted", "intake_started"]
            assert items[3]["payload"] == {"turn": 2}
            assert items[-1]["kind"] == "completed"
            assert done[0]["runId"] != again[0]["runId"]
            assert done[-1]["outcome"]["type"] == "success"
            assert done[-3]["snapshot"]["status"] == "completed"
            assert extract.await_count == 2


async def test_retention_retry(server, monkeypatch):
    """Verify failed checkpoint deletes mark purge_pending and complete cleanly on retry."""
    launch, extract, _ = server
    extract.side_effect = [AUSTIN, TEXAS]

    async with launch() as (client, app):
        await client.put(PREF, json={"currency": "INR"})
        path = (await create(client)).headers["Location"]
        completed = await wait_for(client, path)

        wait = (await create(client, "wait", {"request_text": "Engineer, Texas"})).headers[
            "Location"
        ]
        paused = await wait_for(client, wait, "awaiting_clarification")
        sessions = app.state.db_session_factory

        async with open_checkpointer(get_settings().DATABASE_URL) as saver:
            assert await saver.aget({"configurable": {"thread_id": completed["id"]}}) is None

            config: RunnableConfig = {"configurable": {"thread_id": paused["id"]}}
            assert await saver.aget(config)

            with monkeypatch.context() as patch:
                patch.setattr("app.modules.research.worker.cleanup", AsyncMock())

                async with sessions.begin() as db:
                    await db.execute(
                        update(ResearchRun)
                        .where(ResearchRun.owner_id == "a")
                        .values(expires_at=func.now())
                    )

                assert (await client.get(path)).status_code == 404
                assert (await client.get(wait + "/stream")).status_code == 404
                assert (await client.get(path + "/result")).status_code == 404
                assert (await client.get(ROOT)).json()["items"] == []

                with monkeypatch.context() as failure:
                    failure.setattr(saver, "adelete_thread", AsyncMock(side_effect=RuntimeError()))
                    await cleanup(sessions, saver)

                async with sessions() as db:
                    assert (await db.get(ResearchRun, UUID(paused["id"]))).purge_pending
                    assert not await db.scalar(select(ResearchReport.run_id))

                await cleanup(sessions, saver)
                await cleanup(sessions, saver)
                assert not await saver.aget(config)

                async with sessions() as db:
                    assert not await db.scalar(select(ResearchRun.id))

            assert (await client.get(PREF)).json() == {"currency": "INR"}


async def test_disconnect_during_search(server, monkeypatch):
    """Drive ASGI directly because HTTPX buffers the entire SSE response."""
    from market_cases import FIVE, Jobs

    launch, extract, jobs = server
    entered, release, disconnect = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def slow(*args):
        """Hold search execution open until release is signaled."""
        entered.set()
        await release.wait()

        return await Jobs(FIVE).page(*args)

    jobs.page.side_effect = slow
    monkeypatch.setattr("app.modules.research.stream.POLL_SECONDS", 0.01)
    monkeypatch.setattr("app.modules.research.stream.HEARTBEAT_SECONDS", 0.02)
    monkeypatch.setattr(get_settings(), "PROVIDER_TTL_HOURS", 1)
    frames = []

    async def send(message):
        """Capture streamed SSE chunks and signal client disconnect after a heartbeat."""
        if message["type"] == "http.response.body":
            frames.append(message["body"])

            if b": heartbeat" in message["body"]:
                disconnect.set()

    async def receive():
        """Wait until disconnect is triggered, then emit an ASGI disconnect event."""
        await disconnect.wait()

        return {"type": "http.disconnect"}

    async with launch() as (client, app):
        path = (await create(client, body=BODY | {"target": 5})).headers["Location"]

        try:
            await asyncio.wait_for(entered.wait(), 5)
            scope = dict(
                type="http",
                method="GET",
                path=path + "/stream",
                scheme="http",
                query_string=b"",
                headers=[(b"authorization", b"Bearer offline-test-owner-a")],
            )
            await asyncio.wait_for(app(scope, receive, send), 3)

            assert disconnect.is_set() and b'"stage":"search"' in b"".join(frames)
            assert b"ACTIVITY_SNAPSHOT" in b"".join(frames)
            running = (await client.get(path)).json()
            assert running["status"] == "running" and running["expires_at"]
        finally:
            release.set()

        completed = await wait_for(client, path)
        assert completed["expires_at"] == running["expires_at"]
        jobs.page.assert_awaited_once()
        extract.assert_awaited_once()


async def test_unhealthy_worker_refuses_resume_and_preserves_pause(server):
    """Verify a stopped worker fails create/resume/readiness with 503 while preserving pause."""
    launch, extract, _ = server
    extract.return_value = TEXAS

    async with launch() as (client, app):
        path = (await create(client, body={"request_text": "Engineer, Texas"})).headers["Location"]
        paused = await wait_for(client, path, "awaiting_clarification")

        app.state.worker.cancel()
        await asyncio.gather(app.state.worker, return_exceptions=True)

        reply = dict(
            kind="clarification",
            pause_id=paused["pause"]["pause_id"],
            answers=dict(q1="Data Analyst", q2="Austin"),
        )

        assert (await client.post(path + "/resume", json=reply)).status_code == 503
        assert (await client.get(path)).json() == paused
        assert (await client.get("/health/ready")).status_code == 503
        assert (await create(client, "new")).status_code == 503


async def test_expired_pause_on_restart(server, monkeypatch):
    """An expired interrupt is inaccessible even before the automatic purge completes."""
    from datetime import datetime, timedelta

    launch, extract, _ = server
    extract.return_value = TEXAS
    monkeypatch.setattr(get_settings(), "PAUSE_TTL_HOURS", 2)
    monkeypatch.setattr(get_settings(), "HISTORY_TTL_HOURS", 12)

    async with launch() as (client, app):
        path = (await create(client, body={"request_text": "Engineer, Texas"})).headers["Location"]
        paused = await wait_for(client, path, "awaiting_clarification")
        lifetime = datetime.fromisoformat(paused["expires_at"]) - datetime.fromisoformat(
            paused["created_at"]
        )
        assert timedelta(hours=2) - timedelta(seconds=5) < lifetime < timedelta(hours=2, minutes=1)

        await client.put(PREF, json={"currency": "INR"})

        # Stop the consumer so this row is still present at the next startup.
        app.state.worker.cancel()
        await asyncio.gather(app.state.worker, return_exceptions=True)

        async with app.state.db_session_factory.begin() as db:
            await db.execute(
                update(ResearchRun)
                .where(ResearchRun.id == UUID(paused["id"]))
                .values(expires_at=func.now())
            )

        reply = dict(
            kind="clarification",
            pause_id=paused["pause"]["pause_id"],
            answers=dict(q1="Data Analyst", q2="Austin"),
        )
        assert (await client.post(path + "/resume", json=reply)).status_code == 404
        assert (await create(client, body={"request_text": "Engineer, Texas"})).status_code == 409

    async with launch() as (client, app):
        async with asyncio.timeout(5):
            while True:
                async with app.state.db_session_factory() as db:
                    if not await db.get(ResearchRun, UUID(paused["id"])):
                        break

                await asyncio.sleep(0.02)

        async with open_checkpointer(get_settings().DATABASE_URL) as saver:
            assert not await saver.aget({"configurable": {"thread_id": paused["id"]}})

        assert (await client.get(PREF)).json() == {"currency": "INR"}
        extract.assert_awaited_once()
