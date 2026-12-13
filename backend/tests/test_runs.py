import asyncio
import json
from contextlib import asynccontextmanager
from time import monotonic
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from intake_cases import MARKETS, output
from langchain_core.messages import AIMessage
from market_cases import FIVE, LARGE, Jobs, extract_ads
from pydantic import SecretStr
from sqlalchemy import delete, text
from test_clarification import TEXAS

from app.agent.checkpoints import bootstrap, open_checkpointer, open_store
from app.agent.graph import open_graph
from app.core.config import get_settings
from app.db.models import ResearchRun
from app.main import create_app
from app.providers.jobs.base import JobsError

ROOT = "/api/v1/runs"
BODY = {"request_text": "Data Analyst in Austin, US"}
OTHER = {"Authorization": "Bearer offline-test-owner-b"}
AUSTIN = output(country="US", locality="Austin", location="Austin, US")


async def choose(tool, prompt, model):
    """Select the first available query with plan country, where, and days."""
    data = json.loads(prompt[-1][1])
    args = {k: data[k] for k in ("country", "where", "days")}
    args["query"] = data["available_queries"][0]

    return AIMessage(content="", tool_calls=[dict(name="search_jobs", id="1", args=args)])


@pytest.fixture
async def server(test_engine, monkeypatch, fixed_reference):
    """Configure an offline ASGI app + worker launcher backed by the test database."""
    settings = get_settings()
    url = test_engine.url.render_as_string(hide_password=False)
    await bootstrap(url)

    monkeypatch.setattr(settings, "DATABASE_URL", url)
    monkeypatch.setattr(
        settings,
        "API_TOKENS",
        {"a": SecretStr("offline-test-owner-a"), "b": SecretStr("offline-test-owner-b")},
    )
    monkeypatch.setattr(settings, "JOBS_MAX_REQUESTS", 26)
    monkeypatch.setattr(settings, "JOBS_PAGE_SIZE", 20)
    monkeypatch.setattr("app.modules.research.worker.POLL_SECONDS", 0.02)

    jobs = Jobs(FIVE)
    jobs.page = AsyncMock(wraps=jobs.page)
    extract = AsyncMock(return_value=AUSTIN)

    def offline(config):
        """Open a persistent graph wired with mocked extract, select, analyse, and jobs."""
        return open_graph(
            config, extract, markets=MARKETS, jobs=jobs, select=choose, analyse=extract_ads
        )

    monkeypatch.setattr("app.modules.research.runtime.production_graph", offline)

    @asynccontextmanager
    async def launch():
        """Start an ASGI lifespan and authenticated AsyncClient for owner a."""
        app = create_app()

        async with (
            app.router.lifespan_context(app),
            AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://test",
                headers={"Authorization": "Bearer offline-test-owner-a"},
            ) as client,
        ):
            yield client, app

    try:
        yield launch, extract, jobs
    finally:
        async with test_engine.begin() as connection:
            ids = (
                await connection.scalars(
                    delete(ResearchRun)
                    .where(ResearchRun.owner_id.in_(["a", "b"]))
                    .returning(ResearchRun.id)
                )
            ).all()

        async with open_store(url) as store:
            for owner in ("a", "b"):
                await store.adelete(("users", owner, "preferences"), "market")
        async with open_checkpointer(url) as saver:
            for run_id in ids:
                await saver.adelete_thread(str(run_id))


async def create(client, key="first", body=BODY, **headers):
    """POST /api/v1/runs with an Idempotency-Key and optional override headers."""
    return await client.post(ROOT, json=body, headers={"Idempotency-Key": key, **headers})


async def wait_for(client, path, status="completed"):
    """Poll a run status endpoint until it leaves queued/running and assert target status."""
    async with asyncio.timeout(15):
        while True:
            response = await client.get(path)
            assert response.status_code == 200, response.text
            data = response.json()

            if data["status"] not in ("queued", "running"):
                assert data["status"] == status, data
                return data

            await asyncio.sleep(0.04)


async def test_create_admission_owner_and_slow_provider(server, test_engine):
    """Verify auth, idempotency, owner isolation, capacity limits, and non-blocking polling."""
    launch, extract, jobs = server
    entered, release = asyncio.Event(), asyncio.Event()

    async def slow(*args):
        """Block the provider page call until the release event is set."""
        entered.set()
        await release.wait()

        return await Jobs(FIVE).page(*args)

    jobs.page.side_effect = slow

    async with launch() as (client, app):
        try:
            assert (await create(client, Authorization="")).status_code == 401
            assert (await client.post(ROOT, json=BODY)).status_code == 422
            assert (await create(client, body=BODY | {"owner_id": "b"})).status_code == 422

            pair = await asyncio.gather(create(client), create(client))
            assert sorted(r.status_code for r in pair) == [200, 202], pair[0].text

            path = pair[0].headers["Location"]
            assert path == pair[1].headers["Location"]
            assert (await create(client, body=BODY | {"target": 100})).status_code == 409

            await asyncio.wait_for(entered.wait(), 5)

            for suffix in ("", "/result", "/evidence"):
                assert (await client.get(path + suffix, headers=OTHER)).status_code == 404

            assert (await client.get(path + "/result")).status_code == 409
            assert (await client.get(path + "/evidence")).status_code == 409
            assert (await create(client, **OTHER)).headers["Location"] != path

            for key in ("2", "3", "4"):
                assert (await create(client, key)).status_code == 202

            excess = await create(client, "5")
            assert excess.status_code == 429 and excess.headers["retry-after"]
            assert (await create(client)).status_code == 200

            times = []
            for _ in range(20):
                start = monotonic()
                assert (await client.get(path)).json()["stage"] == "search"
                times.append(monotonic() - start)

            assert sorted(times)[18] < 1

            async with test_engine.connect() as conn:
                assert not await conn.scalar(
                    text(
                        "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
                        "AND state='idle in transaction'"
                    )
                )

            with pytest.raises(RuntimeError, match="already running"):
                async with launch():
                    pytest.fail("Second worker started")
        finally:
            release.set()

        await wait_for(client, path)
        assert extract.await_count >= 1


@pytest.mark.parametrize("count", [0, 5, 100, 201])
async def test_report_and_evidence_across_restart(server, count, monkeypatch):
    """Verify JSON/Markdown reports and cursor-paginated evidence survive worker restarts."""
    launch, extract, jobs = server
    jobs.rows = FIVE if count == 5 else LARGE[:count]

    if count == 5:
        extract.return_value = AUSTIN | {
            "candidate_titles": ["Data Analytics Specialist", "Data Analysis Specialist"]
        }

    if count == 100:
        monkeypatch.setattr(get_settings(), "JOBS_PAGE_SIZE", 50)

    async with launch() as (client, _):
        response = await create(client, body=BODY if count != 201 else BODY | {"target": 201})
        assert response.status_code == 202, response.text

        path = response.headers["Location"]
        run = await wait_for(client, path)
        assert run["result_kind"] == ("brief" if count else "no_evidence")

        result = await client.get(path + "/result")
        assert result.headers["cache-control"] == "no-store" and result.headers["x-request-id"]

        data = result.json()
        assert data["run_id"] == run["id"] and data["run_notes"]["n"] == count

        if count == 100:
            assert jobs.page.await_count == 2

        if count == 201:
            assert jobs.page.await_count == 11 and float(data["metrics"]["median"]) == 60000

        if count == 5:
            assert float(data["metrics"]["median"]) == 70000 and run["warnings"]
            assert len(data["run_notes"]["attempts"]) == 3
            widened = [a["payload"] for a in run["activities"] if a["kind"] == "search_broadened"]
            assert [p["days"] for p in widened] == [45, 60]
            assert all(p["eligible"] == 5 and p["reason"] == "below_target" for p in widened)

    async with launch() as (client, _):
        assert (await client.get(path)).json()["activities"] == run["activities"]
        assert (await client.get(path + "/result")).json() == data

        md = await client.get(path + "/result?format=markdown")
        assert md.headers["content-type"] == "text/markdown; charset=utf-8"
        assert ("No eligible adverts" if not count else "PostgreSQL") in md.text

        endpoint = path + "/evidence"
        assert (await client.get(endpoint + "?fact_id=bad")).status_code == 404
        assert (await client.get(endpoint, headers=OTHER)).status_code == 404

        pages = []
        params = {"limit": "17"}
        while True:
            page = (await client.get(endpoint, params=params)).json()
            pages.extend(item["evidence_id"] for item in page["items"])
            if not page["next_cursor"]:
                break
            params["cursor"] = page["next_cursor"]

        assert len(pages) == count and pages == sorted(set(pages))

        if count:
            skill = endpoint + "?fact_id=skill.python"
            support = (await client.get(skill + "&limit=1")).json()
            assert support["items"][0]["calculation"]["unit"]

            base = (await client.get(skill + "&set=base&limit=100")).json()
            assert len(base["items"]) == min(count, 100)

            if count == 201:
                for name, expected in [("python", 101), ("postgresql", 201)]:
                    url = endpoint + "?fact_id=skill." + name + "&limit=100"
                    ids = []
                    page = (await client.get(url)).json()

                    while True:
                        ids.extend(item["evidence_id"] for item in page["items"])
                        if not page["next_cursor"]:
                            break
                        page = (await client.get(url + "&cursor=" + page["next_cursor"])).json()

                    assert len(ids) == len(set(ids)) == expected

                assert (
                    await client.get(skill + "&set=base&cursor=" + support["next_cursor"])
                ).status_code == 422

        extract.assert_awaited_once()


async def test_pause_restart_and_competing_answers(server):
    """Verify clarification pause survival across restarts and race-free resume receipts."""
    launch, extract, jobs = server
    extract.side_effect = [TEXAS, AUSTIN | {"location": "Austin"}]

    async with launch() as (client, _):
        path = (
            await create(client, body={"request_text": "Engineer, Texas", "target": 5})
        ).headers["Location"]
        paused = await wait_for(client, path, "awaiting_clarification")
        jobs.page.assert_not_awaited()

    async with launch() as (client, _):
        assert (await client.get(path)).json() == paused

        url = path + "/resume"
        body: dict = dict(
            kind="clarification",
            pause_id=paused["pause"]["pause_id"],
            answers=dict(q1="Data Analyst", q2="Austin"),
        )
        assert (await client.post(url, json=body, headers=OTHER)).status_code == 404

        for invalid in [
            {"kind": "review"},
            {"answers": {}},
            {"answers": {"q1": "", "q2": "Austin"}},
            {"answers": body["answers"] | {"q3": "x"}},
        ]:
            assert (await client.post(url, json=body | invalid)).status_code == 422

        stale = await client.post(url, json=body | {"pause_id": "stale"})
        assert stale.status_code == 409 and stale.json()["error"]["code"] == "STALE_PAUSE"

        other = body | {"answers": {"q1": "Data Analyst", "q2": "Austin, US"}}
        replies = [body, body, other]
        results = await asyncio.gather(*(client.post(url, json=b) for b in replies))
        codes = [r.status_code for r in results]
        assert codes.count(202) == 1

        winner = replies[codes.index(202)]
        await wait_for(client, path)

        for reply in replies:
            assert (await client.post(url, json=reply)).status_code == (
                200 if reply == winner else 409
            )

        report = (await client.get(path + "/result")).json()
        assert len(report["run_notes"]["exchanges"]) == 1
        assert report["run_id"] == paused["id"] and extract.await_count == 2
        jobs.page.assert_awaited_once()


async def test_outage(server):
    """Verify provider failures transition the run to failed with SOURCE_UNAVAILABLE."""
    launch, _, jobs = server
    jobs.page.side_effect = JobsError("contract")

    async with launch() as (client, _):
        path = (await create(client)).headers["Location"]
        failed = await wait_for(client, path, "failed")

        assert failed["problem"]["code"] == "SOURCE_UNAVAILABLE"
        stream = await client.get(path + "/stream")
        error = json.loads(stream.text.strip().splitlines()[-1].removeprefix("data: "))
        assert error["type"] == "RUN_ERROR" and error["code"] == "SOURCE_UNAVAILABLE"
        assert (await client.get(path + "/result")).status_code == 409


@pytest.mark.parametrize("phase", ["intake", "pause", "report"])
async def test_database_failure_and_recovery(server, test_engine, phase):
    """Verify transactional DB failures roll back cleanly and recover on worker restart."""
    from sqlalchemy import event
    from sqlalchemy.exc import OperationalError

    launch, extract, jobs = server
    if phase == "pause":
        extract.return_value = TEXAS

    async with launch() as (client, app):
        # Fail a real transaction before commit, after the saver has advanced for
        # both projections. The terminal transaction must roll back in full.
        def fail_write(conn, cursor, statement, parameters, context, many):
            """Raise OperationalError for the targeted SQL statement in this test phase."""
            if (
                (phase == "intake" and statement.startswith("INSERT INTO research_runs"))
                or (
                    phase == "pause"
                    and statement.startswith("UPDATE research_runs")
                    and "pause=" in statement
                )
                or (phase == "report" and statement.startswith("INSERT INTO research_reports"))
            ):
                raise OperationalError("simulated", {}, OSError("offline"))

        engine = app.state.db_engine.sync_engine
        event.listen(engine, "before_cursor_execute", fail_write)

        response = await create(
            client, body={"request_text": "Engineer, Texas"} if phase == "pause" else BODY
        )

        if phase == "intake":
            assert response.status_code == 503
            event.remove(engine, "before_cursor_execute", fail_write)
            assert (await create(client)).status_code == 202
            return

        path = response.headers["Location"]
        await asyncio.wait_for(app.state.worker, 5)
        pending = (await client.get(path)).json()["activities"]
        assert not {"completed", "clarification_requested"} & {a["kind"] for a in pending}

        assert (await client.get("/health/ready")).status_code == 503
        assert (await client.get(path)).json()["status"] == "running"
        assert (await client.get(path + "/result")).status_code == 409

        async with test_engine.connect() as connection:
            assert not await connection.scalar(text("SELECT count(*) FROM research_reports"))

    calls = jobs.page.await_count

    async with launch() as (client, _):
        failed = await wait_for(client, path, "failed")
        assert failed["problem"]["code"] == "EXECUTION_INTERRUPTED"
        assert failed["activities"][:-1] == pending
        assert failed["activities"][-1]["payload"] == {"code": "EXECUTION_INTERRUPTED"}
        assert jobs.page.await_count == calls
        extract.assert_awaited_once()


async def test_missing_resume_checkpoint(server, monkeypatch):
    """Verify missing LangGraph checkpoints on resume mark the run RECOVERY_REQUIRED."""
    launch, extract, jobs = server
    extract.return_value = TEXAS

    async with launch() as (client, _):
        path = (await create(client, body={"request_text": "Engineer, Texas"})).headers["Location"]
        paused = await wait_for(client, path, "awaiting_clarification")

        # Leave the accepted resume in the database until a new lifespan starts.
        with monkeypatch.context() as patch:
            patch.setattr("app.modules.research.worker.claim", AsyncMock(return_value=None))
            response = await client.post(
                path + "/resume",
                json={
                    "kind": "clarification",
                    "pause_id": paused["pause"]["pause_id"],
                    "answers": {"q1": "Data Analyst", "q2": "Austin"},
                },
            )
            assert response.status_code == 202

            async with open_checkpointer(get_settings().DATABASE_URL) as saver:
                await saver.adelete_thread(paused["id"])

    async with launch() as (client, _):
        failed = await wait_for(client, path, "failed")
        assert failed["problem"]["code"] == "RECOVERY_REQUIRED"
        extract.assert_awaited_once()
        jobs.page.assert_not_awaited()


@pytest.mark.parametrize("lose_lock", [True, False])
async def test_active_cancellation_preserves_queue(server, monkeypatch, lose_lock):
    """Verify lock loss or shutdown cancels active work and leaves queued runs intact."""
    from app.modules.research import worker

    launch, extract, jobs = server
    entered, cancelled = asyncio.Event(), asyncio.Event()

    async def hang(*args):
        """Block indefinitely until cancelled, recording the cancellation event."""
        entered.set()

        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    jobs.page.side_effect = hang
    monkeypatch.setattr(worker, "SHUTDOWN_SECONDS", 0.05)

    async with launch() as (client, app):
        first = (await create(client)).headers["Location"]
        await asyncio.wait_for(entered.wait(), 5)
        second = (await create(client, "second", BODY | {"target": 5})).headers["Location"]

        if lose_lock:
            original = worker.check_lock

            async def release(connection):
                """Drop the advisory lock before delegating to the real lock check."""
                await connection.execute("SELECT pg_advisory_unlock_all()")
                await original(connection)

            monkeypatch.setattr(worker, "check_lock", release)
            await asyncio.wait_for(app.state.worker, 4)
            assert (await client.get("/health/ready")).status_code == 503
            assert (await create(client, "rejected")).status_code == 503
            assert (await create(client)).status_code == 200
            monkeypatch.setattr(worker, "check_lock", original)

    assert cancelled.is_set() and extract.await_count == 1
    jobs.page.side_effect = None

    async with launch() as (client, _):
        assert (await wait_for(client, first, "failed"))["problem"][
            "code"
        ] == "EXECUTION_INTERRUPTED"
        await wait_for(client, second)
        assert jobs.page.await_count == 2 and extract.await_count == 2


async def test_startup_and_openapi_without_provider_traffic(test_engine, monkeypatch, model_window):
    """Verify app startup, health checks, and OpenAPI schema generation make no external calls."""
    settings = get_settings()
    url = test_engine.url.render_as_string(hide_password=False)
    await bootstrap(url)

    monkeypatch.setattr(settings, "DATABASE_URL", url)
    monkeypatch.setattr(
        settings, "API_TOKENS", {"reviewer": SecretStr("offline-example-principal")}
    )

    for name in ("GEMINI_API_KEY", "ADZUNA_APP_ID", "ADZUNA_APP_KEY"):
        monkeypatch.setattr(settings, name, SecretStr("offline-test-credential"))

    app = create_app()

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        assert (await client.get("/health/ready")).status_code == 200
        assert (await client.get("/health/live")).status_code == 200

        paths = app.openapi()["paths"]
        assert {key for key in paths if key.startswith(ROOT)} == {
            ROOT,
            ROOT + "/{id}",
            ROOT + "/{id}/resume",
            ROOT + "/{id}/result",
            ROOT + "/{id}/stream",
            ROOT + "/{id}/evidence",
        }
        assert "offline-test-credential" not in str(paths)

    assert app.state.worker.done() and not app.state.worker.cancelled()
    assert model_window.used == model_window.limits.daily_used


async def test_graceful_shutdown_commits_active_work(server):
    """Verify graceful lifespan shutdown waits for in-flight work to commit its completion."""
    launch, extract, jobs = server
    entered = asyncio.Event()
    release = asyncio.Event()

    async def finish(*args):
        """Signal entry, wait for release, and return a synthetic job page."""
        entered.set()
        await release.wait()

        return await Jobs(FIVE).page(*args)

    jobs.page.side_effect = finish

    async with launch() as (client, app):
        path = (await create(client, body=BODY | {"target": 5})).headers["Location"]
        await asyncio.wait_for(entered.wait(), 5)
        asyncio.get_running_loop().call_later(0.05, release.set)

    assert app.state.worker.done() and not app.state.worker.cancelled()

    async with launch() as (client, _):
        assert (await client.get(path)).json()["status"] == "completed"
        extract.assert_awaited_once()
        jobs.page.assert_awaited_once()
