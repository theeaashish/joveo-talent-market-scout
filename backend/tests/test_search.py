from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from google.genai.models import AsyncModels
from google.genai.types import GenerateContentResponse
from intake_cases import CLEAR, MARKETS, bootstrap, output
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import SecretStr

from app.agent.checkpoints import bootstrap as setup_checkpoints
from app.agent.checkpoints import open_checkpointer
from app.agent.graph import build_graph, start
from app.agent.schemas.intake import HiringRequest
from app.agent.schemas.search import SearchLimits
from app.providers.jobs.adzuna import Adzuna
from app.providers.llm.gemini import gemini_selector

TITLE = "Data Analyst"
ALT = "Data Analytics Specialist"
ARGS = dict(query=TITLE, country="IN", where="Bengaluru", days=30)
LIMITS = SearchLimits(page_size=50, max_requests=26)
NOW = datetime.now(UTC)


def job(index, age=2, **changes):
    """Build a synthetic Adzuna job listing dictionary with optional field overrides."""
    return (
        dict(
            id=str(index),
            title=TITLE,
            description=f"Private snippet {index}",
            company={"display_name": "Atlas"},
            location={"area": ["India", "Karnataka", "Bangalore"]},
            created=(NOW - timedelta(days=age)).isoformat(),
        )
        | changes
    )


def call(**changes):
    """Build a synthetic search_jobs tool call dictionary."""
    return {"name": "search_jobs", "args": ARGS | changes, "id": "call"}


def message(*calls):
    """Build an AIMessage containing the given tool call payloads."""
    return AIMessage(content="", tool_calls=list(calls))


def gemini_call(**changes):
    """Build a synthetic GenerateContentResponse containing a search_jobs function call."""
    return GenerateContentResponse.model_validate(
        {
            "candidates": [
                {
                    "content": {
                        "role": "model",
                        "parts": [
                            {"function_call": {"name": "search_jobs", "args": ARGS | changes}}
                        ],
                    },
                    "finish_reason": "STOP",
                }
            ],
        }
    )


def mock_client(pages, requests):
    """Create an httpx.AsyncClient backed by a mock transport popping queued pages."""

    def handle(request):
        """Record the outgoing request and return or raise the next queued page item."""
        requests.append(request)
        page = pages.pop(0)

        if isinstance(page, Exception):
            raise page

        if isinstance(page, httpx.Response):
            return page

        return httpx.Response(200, json={"results": page, "count": 999999})

    return httpx.AsyncClient(transport=httpx.MockTransport(handle))


def provider(client):
    """Create an Adzuna provider instance using test credentials."""
    return Adzuna(client, SecretStr("fake-app-id"), SecretStr("fake-app-key"))


async def run(pages, *, choices=None, target=100, limits=LIMITS, scope=None, selector=None):
    """Run the full intake-and-search graph against mocked pages and return final state."""
    requests = []
    initial = bootstrap(HiringRequest(request_text=CLEAR, target=target))
    extract = AsyncMock(return_value=scope or output())
    select = selector or AsyncMock(side_effect=choices or [message(call())])

    async with mock_client(pages, requests) as client:
        graph = build_graph(
            extract,
            markets=MARKETS,
            jobs=provider(client),
            select=select,
            limits=limits,
            checkpointer=InMemorySaver(),
        )
        snapshot = await start(graph, initial)

    assert not snapshot.next
    assert "fake-app" not in str(snapshot.values)
    assert not pages

    return snapshot.values, requests


async def test_gemini_tool_selection_and_cross_round_dedup(monkeypatch, caplog):
    """Verify native Gemini tool calling, cross-round deduplication, and safe logging."""
    caplog.set_level("INFO", logger="httpx")
    generate = AsyncMock(side_effect=[gemini_call(query=ALT), gemini_call(days=45)])
    monkeypatch.setattr(AsyncModels, "generate_content", generate)

    first = job(1, salary_min=90000)
    duplicate = job(1, salary_min=80000)

    state, requests = await run(
        [[first], [], [duplicate, job(2), first | {"id": "alternate"}]],
        selector=gemini_selector(SecretStr("offline")),
        target=2,
        scope=output(candidate_titles=["Business Analyst", ALT]),
    )

    assert state["plan"].variants == [ALT]
    assert state["route"] == "analysis_ready"
    assert state["stop_reason"] == "TARGET_MET"
    assert state["eligible_ids"] == ["p0001", "p0002"]
    assert state["stats"].duplicates == 2

    posting = state["candidates"]["p0001"]
    assert len(posting.origins) == 3 and posting.pay_conflict and not posting.salary_min
    assert [(r.url.params["what"], r.url.path) for r in requests] == [
        (ALT, "/v1/api/jobs/in/search/1"),
        (ALT, "/v1/api/jobs/in/search/2"),
        (TITLE, "/v1/api/jobs/in/search/1"),
    ]
    assert all(r.url.params["where"] == "Bengaluru" for r in requests)
    assert "fake-app" not in caplog.text

    for invocation in generate.await_args_list:
        config = invocation.kwargs["config"]
        declaration = config.tools[0].function_declarations[0]
        assert declaration.name == "search_jobs"
        assert set(declaration.parameters.properties) == set(ARGS)
        assert config.http_options.retry_options.attempts == 1
        assert config.max_output_tokens == 1024
        assert "Private snippet" not in str(invocation.kwargs)

    assert generate.await_count == 2


@pytest.mark.parametrize(
    "invalid",
    [
        message(),
        message(call(), call()),
        message(call() | {"name": "other"}),
        message(call(country="US")),
        message(call(where="Delhi")),
        message(call(days="30")),
        message(call(query="Analyst")),
        message(call(days=45)),
        message(call(page=2)),
        message(call(url="https://example.org")),
    ],
)
async def test_invalid_calls_never_dispatch(invalid):
    """Verify invalid or out-of-plan tool calls fail with INVALID_TOOL_CALL before HTTP dispatch."""
    state, requests = await run([], choices=[invalid, invalid])

    assert state["problem"].code == "INVALID_TOOL_CALL"
    assert len(state["selection_attempts"]) == 2 and not requests


async def test_postgres_evidence_restart(test_engine):
    """Verify search evidence and attempt state persist cleanly in PostgreSQL checkpoints."""
    url = test_engine.url.render_as_string(hide_password=False)
    await setup_checkpoints(url)

    initial = bootstrap(HiringRequest(request_text=CLEAR, target=2))
    config: RunnableConfig = {"configurable": {"thread_id": initial["run_id"]}}
    requests = []
    select = AsyncMock(side_effect=[message(call()), message(call(query=ALT, days=45))])
    extract = AsyncMock(return_value=output(candidate_titles=[ALT]))

    try:
        async with mock_client([[job(1)], [], [job(1), job(2)]], requests) as client:
            async with open_checkpointer(url) as saver:
                graph = build_graph(
                    extract,
                    markets=MARKETS,
                    checkpointer=saver,
                    jobs=provider(client),
                    select=select,
                    limits=LIMITS,
                )
                result = await start(graph, initial)

            async with open_checkpointer(url) as saver:
                graph = build_graph(
                    extract,
                    markets=MARKETS,
                    checkpointer=saver,
                    jobs=provider(client),
                    select=select,
                    limits=LIMITS,
                )
                saved = await graph.aget_state(config)
                assert saved.values == result.values
                assert saved.values["candidates"]["p0001"].origins[-1].round_index == 1
                assert saved.values["stats"].retained == 2
                assert saved.values["attempts"][0].pages[0].gain == 1

                with pytest.raises(ValueError, match="already exists"):
                    await start(graph, initial)

                assert len(requests) == 3
    finally:
        async with open_checkpointer(url) as saver:
            await saver.adelete_thread(initial["run_id"])


@pytest.mark.parametrize("count", [100, 105])
async def test_page_gain_and_overshoot(count):
    """Verify target satisfaction stops pagination while keeping full-page overshoot rows."""
    pages = []
    offset = 0

    for gain in [38, 41, count - 79]:
        pages.append([job(i) for i in range(offset, offset + gain)] + [job(0)] * (50 - gain))
        offset += gain

    state, requests = await run(pages)

    assert len(requests) == 3
    assert state["stats"].retained == count and state["stats"].raw == 150
    assert state["stop_reason"] == "TARGET_MET" and state["round_index"] == 0


async def test_gain_resets_and_stall_is_not_exhaustion():
    """Verify non-zero page gain resets stall counters and repeated pages mark STALLED."""
    pages = [
        [job(1)],
        [job(2, title="Accountant")],
        [job(3)],
        [job(4, title="Accountant")],
        [job(5, title="Accountant")],
    ]
    state, _ = await run(pages)

    assert [p.gain for p in state["attempts"][0].pages] == [1, 0, 1, 0, 0]
    assert state["stop_reason"] == "STALLED" and state["route"] == "analysis_ready"

    repeated = [job(1, title="Accountant"), job(2, title="Accountant")]
    state, _ = await run([repeated, repeated[::-1]])

    assert state["attempts"][0].outcome == "repeated"
    assert state["problem"].code == "SEARCH_STALLED"


@pytest.mark.parametrize("age,days", [(35, [30, 45]), (55, [30, 45, 60])])
async def test_promote_without_network(age, days):
    """Verify broadening promotes previously too-old candidates without extra provider calls."""
    state, requests = await run([[job(1, age)], []], target=1)

    assert [a.days for a in state["attempts"]] == days
    assert state["attempts"][-1].promoted == 1
    assert state["stats"].exclusions == {} and state["eligible_ids"] == ["p0001"]
    assert len(requests) == 2


async def test_local_dates_continue_unseen_cursor():
    """Verify resuming a date-only stalled query continues from the next unseen page cursor."""
    state, requests = await run(
        [[job(1, 40)], [job(2, 40)], [job(3)]],
        target=3,
        choices=[message(call()), message(call(days=45))],
    )

    assert [r.url.path[-1] for r in requests] == ["1", "2", "3"]
    assert state["stats"].retained == 3


@pytest.mark.parametrize("empty", [False, True])
async def test_three_unique_queries(empty):
    """Verify executing three unique title queries across all windows ends with ROUNDS_EXHAUSTED."""
    third = "Data Analysis Specialist"
    choices = [
        message(call()),
        message(call(query=ALT, days=45)),
        message(call(query=third, days=60)),
    ]
    pages = [[], [], []] if empty else [[job(1)], [], [job(2)], [], [job(3)], []]
    state, _ = await run(pages, scope=output(candidate_titles=[ALT, third]), choices=choices)

    assert [a.days for a in state["attempts"]] == [30, 45, 60]
    assert state["stop_reason"] == "ROUNDS_EXHAUSTED"
    assert state["stats"].retained == (0 if empty else 3)
    assert state["route"] == ("no_evidence" if empty else "analysis_ready")


async def test_no_replay_after_invalid_widening():
    """Verify invalid widening tool calls record a warning without re-dispatching prior queries."""
    state, requests = await run(
        [[job(1)], []],
        scope=output(candidate_titles=[ALT]),
        choices=[message(call()), message(call(days=45)), message(call(days=45))],
    )

    assert state["route"] == "analysis_ready" and state["problem"] is None
    assert "INVALID_TOOL_CALL" in state["warnings"] and len(requests) == 2


async def test_strict_constraints_and_loss_counts():
    """Verify role, location, seniority, work mode, skill negation, and date exclusions."""
    base = dict(title="Sr. Data Analyst", description="Remote with C++ and Postgres")
    rows = [
        job(i) | base | change
        for i, change in enumerate(
            [
                {},
                {"title": "Senior Data Scientist"},
                {"title": "Junior Data Analyst"},
                {"location": {"area": ["US", "Bangalore"]}},
                {"location": {"display_name": "Bangalore"}},
                {"description": "Hybrid with C++ and PostgreSQL"},
                {"description": "Remote C and Postgres"},
                {"description": "Remote C++ and Postgres not required"},
                {"created": "unknown"},
                {"description": "C++ and Postgres"},
                {"title": "Data Analyst"},
                {"description": "No remote work. C++ and Postgres"},
            ]
        )
    ]
    state, _ = await run(
        [rows, []],
        scope=output(work_mode="remote", seniority="senior", required_skills=["C++", "PostgreSQL"]),
    )

    assert state["eligible_ids"] == ["p0001"]
    assert state["candidates"]["p0001"].skill_spans == {"C++": "C++", "PostgreSQL": "Postgres"}
    assert state["stats"].excluded == 11
    assert set(state["stats"].exclusions) == {
        "role",
        "location",
        "seniority",
        "work_mode",
        "unknown_date",
        "skill:C++",
        "skill:PostgreSQL",
    }
    assert "SKILL_FILTER_BIAS" in state["warnings"]


async def test_missing_identity_and_canonical_links():
    """Verify canonical URL stripping, fallback content hashing, and malformed row handling."""
    link = "https://www.adzuna.com/jobs/land/ad/123"
    first = job(1, id=None, company=None, redirect_url=link + "?tracking=1")
    second = job(2, id=None)
    rows = [
        first,
        first | {"redirect_url": link + "?tracking=2"},
        second,
        second,
        first | {"redirect_url": "https://evil.example"},
        {},
        second | {"company": {"display_name": "Other"}},
    ]
    state, _ = await run([rows, []])
    stats = state["stats"]

    assert (stats.raw, stats.retained, stats.malformed, stats.duplicates) == (7, 3, 2, 2)
    assert state["candidates"]["p0001"].url == link


@pytest.mark.parametrize("size,count", [(20, 24), (50, 12)])
async def test_run_page_and_raw_limits(size, count):
    """Verify max_pages and max_rows budgets stop collection with BUDGET stop_reason."""
    pages = [[job(i)] * size for i in range(count)]
    state, _ = await run(pages, limits=SearchLimits(page_size=size, max_requests=26))

    assert state["stats"].raw == size * count and state["stats"].retained == count
    assert state["stop_reason"] == "BUDGET"


async def test_cap_and_raw_clipping():
    """Verify the 300-row eligible overflow cap and max_rows raw clipping."""
    rows = [job(i) for i in range(330)]
    state, _ = await run(
        [rows[i : i + 50] for i in range(0, 250, 50)] + [rows[250:290], rows[290:]], target=300
    )

    assert state["stats"].overflow == 30 and state["eligible_ids"][-1] == "p0300"

    state, _ = await run([rows[:10]], limits=SearchLimits(max_rows=3))

    assert state["stats"].skipped == 7 and state["stats"].retained == 3
    assert "TRUNCATED" in state["warnings"]


@pytest.mark.parametrize(
    "page,code",
    [
        (httpx.Response(400), "query"),
        (httpx.Response(401), "credentials"),
        (httpx.Response(403), "credentials"),
        (httpx.Response(302), "contract"),
        (httpx.Response(200, text="bad"), "contract"),
        (httpx.Response(200, json={}), "contract"),
        ([{}, {"title": ""}], "malformed_page"),
        (httpx.Response(200, content=b" " * (2 * 1024 * 1024 + 1)), "oversized"),
        (httpx.Response(429, headers={"Retry-After": "999"}), "rate_limit"),
    ],
)
async def test_fatal_pages(page, code):
    """Verify non-retryable or malformed provider pages fail immediately without retrying."""
    state, requests = await run([page])

    assert len(requests) == 1 and state["problem"].code == "SOURCE_UNAVAILABLE"
    assert state["attempts"][0].pages[0].failures == [code]


@pytest.mark.parametrize("partial", [True, False])
async def test_transient_failure(monkeypatch, partial):
    """Verify transient provider errors retry once and preserve partial evidence when available."""
    sleep = AsyncMock()
    monkeypatch.setattr("app.agent.collection.sleep", sleep)
    pages = [[job(1)]] if partial else []

    state, requests = await run(pages + [httpx.ReadTimeout("secret"), httpx.Response(503)])

    assert requests[-1].url == requests[-2].url
    assert state["stop_reason"] == "PROVIDER_ERROR"
    assert state["stats"].requests == 2 + partial and state["stats"].pages == 1 + partial
    assert state["route"] == ("analysis_ready" if partial else "stop")
    assert "secret" not in str(state)
    sleep.assert_awaited_once()


async def test_retry_budget(monkeypatch):
    """Verify Retry-After delays and retry budget tracking across multiple transient 429s."""
    sleep = AsyncMock()
    monkeypatch.setattr("app.agent.collection.sleep", sleep)
    pages = []

    for index in range(3):
        pages.append(httpx.Response(429, headers={"Retry-After": "3"}))
        if index < 2:
            pages.append([job(index)])

    state, _ = await run(pages)

    assert [c.args for c in sleep.await_args_list] == [(3,), (3,)]
    assert state["stats"].requests == 5 and state["stats"].pages == 3
    assert state["stats"].retained == 2 and state["route"] == "analysis_ready"


async def test_no_results_when_budget_prevents_completion():
    """Verify exhausting max_requests with zero retained rows surfaces BUDGET_EXHAUSTED."""
    state, _ = await run([[job(1, title="Other")]], limits=SearchLimits())

    assert state["problem"].code == "BUDGET_EXHAUSTED"
    assert state["stats"].requests == 1


async def test_failed_synchronous_checkpoint_stops_dispatch():
    """Verify failing to persist the selected tool call prevents HTTP dispatch."""

    class FailingSaver(InMemorySaver):
        """Test checkpointer that fails when persisting a non-empty tool selection."""

        async def aput(self, config, checkpoint, metadata, new_versions):
            """Raise RuntimeError if the checkpoint contains a pending tool selection."""
            if checkpoint["channel_values"].get("selection"):
                raise RuntimeError("checkpoint unavailable")

            return await super().aput(config, checkpoint, metadata, new_versions)

    select = AsyncMock(return_value=message(call()))
    requests = []
    initial = bootstrap(HiringRequest(request_text=CLEAR))

    async with mock_client([], requests) as client:
        graph = build_graph(
            AsyncMock(return_value=output()),
            markets=MARKETS,
            checkpointer=FailingSaver(),
            jobs=provider(client),
            select=select,
        )

        with pytest.raises(RuntimeError, match="checkpoint unavailable"):
            await start(graph, initial)

        with pytest.raises(ValueError, match="already exists"):
            await start(graph, initial)

    assert not requests
    select.assert_awaited_once()


async def test_postgres_disconnect_after_collection(test_engine):
    """Verify disconnecting PostgreSQL mid-fetch leaves the checkpoint paused before fetch."""
    import psycopg

    url = test_engine.url.render_as_string(hide_password=False)
    await setup_checkpoints(url)

    initial = bootstrap(HiringRequest(request_text=CLEAR))
    requests = []
    select = AsyncMock(return_value=message(call()))

    try:
        async with open_checkpointer(url) as saver:

            async def handle(request: httpx.Request) -> httpx.Response:
                """Close the checkpoint DB connection mid-request before returning a page."""
                requests.append(request)
                # Disconnect between saver operations. Closing libpq during a
                # pending write can free a native handle while it is in use.
                async with saver.lock:
                    await saver.conn.close()

                return httpx.Response(200, json={"results": [job(1)]})

            async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
                graph = build_graph(
                    AsyncMock(return_value=output()),
                    markets=MARKETS,
                    checkpointer=saver,
                    jobs=provider(client),
                    select=select,
                )

                with pytest.raises(psycopg.Error):
                    await start(graph, initial)

        async with open_checkpointer(url) as saver:
            graph = build_graph(
                AsyncMock(return_value=output()),
                markets=MARKETS,
                checkpointer=saver,
                jobs=provider(client),
                select=select,
            )

            with pytest.raises(ValueError, match="already exists"):
                await start(graph, initial)

            saved = await graph.aget_state({"configurable": {"thread_id": initial["run_id"]}})
            assert not saved.values["eligible_ids"] and saved.next == ("fetch",)
            assert len(requests) == 1
    finally:
        async with open_checkpointer(url) as saver:
            await saver.adelete_thread(initial["run_id"])


async def test_clarification_preserves_region_and_excludes_human_time(monkeypatch):
    """Verify region context survives clarification and human wait time is excluded from budget."""
    from unittest.mock import Mock

    from app.agent.graph import pending_clarification, resume

    clock = Mock(return_value=0)
    for module in ("graph", "nodes.intake", "nodes.search", "collection"):
        monkeypatch.setattr(f"app.agent.{module}.monotonic", clock)

    async def extract(context, model, correction):
        """Simulate region prompt on initial run and clarified city on resume."""
        clock.return_value += 20
        if not context.exchanges:
            return output(location="Texas", locality="Texas", country="US", geography="region")

        return output(role=None, location="Austin", locality="Austin", country="US")

    async def select(tool, prompt, model):
        """Advance the active clock and select Austin, US for search."""
        clock.return_value += 10

        return message(call(country="US", where="Austin"))

    initial = bootstrap(HiringRequest(request_text="Data Analyst, Texas", target=1))
    requests = []
    pages = [
        [
            job(1, location={"area": ["US", "Minnesota", "Austin"]}),
            job(2, location={"area": ["US", "Texas", "Austin"]}),
        ]
    ]

    async with mock_client(pages, requests) as client:
        graph = build_graph(
            extract,
            markets=MARKETS,
            checkpointer=InMemorySaver(),
            jobs=provider(client),
            select=select,
            limits=LIMITS,
        )
        pause = pending_clarification(await start(graph, initial))
        assert pause and not requests

        clock.return_value += 50000
        result = await resume(
            graph,
            initial["run_id"],
            {
                "kind": pause.kind,
                "pause_id": pause.pause_id,
                "answers": {"q1": "Austin, Texas, US"},
            },
        )

        assert result.values["eligible_ids"] == ["p0002"]
        assert result.values["plan"].region == "Texas"
        assert result.values["active_seconds"] == 50


async def test_shared_deadline_blocks_fetch(monkeypatch):
    """Verify exhausting the shared active deadline during selection skips HTTP fetching."""
    from unittest.mock import Mock

    clock = Mock(return_value=0)
    for module in ("graph", "nodes.intake", "nodes.search", "collection"):
        monkeypatch.setattr(f"app.agent.{module}.monotonic", clock)

    async def select(tool, prompt, model):
        """Advance active time to the 470-second deadline before returning a tool call."""
        clock.return_value = 470

        return message(call())

    state, requests = await run([], selector=select)

    assert state["problem"].code == "BUDGET_EXHAUSTED"
    assert state["active_seconds"] == 470 and not requests


@pytest.mark.parametrize("days", [30, 45, 60])
async def test_exact_window_and_timezone(days):
    """Verify exact inclusive day-window cutoffs and timezone conversion during evaluation."""
    from app.agent.relevance import evaluate
    from app.providers.jobs.adzuna import parse_listing

    state, _ = await run([[]])
    plan = state["plan"].model_copy(update={"as_of": NOW})
    cutoff = NOW - timedelta(days=days)

    for date, reasons in [
        (cutoff.astimezone(), []),
        (cutoff - timedelta(seconds=1), ["too_old"]),
        (NOW + timedelta(seconds=1), ["future"]),
    ]:
        row = parse_listing(job(1, created=date.isoformat()))
        assert row and evaluate(row, plan, days)[0] == reasons


async def test_tool_repair_and_denial():
    """Verify empty tool calls trigger a repair retry and Unavailable terminates safely."""
    from app.providers.llm.gemini import Unavailable

    state, requests = await run([[]], choices=[message(), message(call())])
    assert state["route"] == "no_evidence" and len(requests) == 1

    state, requests = await run([], choices=[Unavailable()])
    assert state["problem"].code == "MODEL_UNAVAILABLE" and not requests


async def test_cross_round_request_budget(monkeypatch):
    """Verify max_requests applies cumulatively across retries and multiple search rounds."""
    monkeypatch.setattr("app.agent.collection.sleep", AsyncMock())

    state, requests = await run(
        [[job(1)], [], httpx.Response(503), [job(1), job(2)]],
        scope=output(candidate_titles=[ALT]),
        limits=SearchLimits(max_requests=4),
        choices=[message(call()), message(call(query=ALT, days=45))],
    )

    assert len(requests) == state["stats"].requests == 4
    assert state["stats"].pages == 3 and state["stats"].retained == 2
    assert state["stop_reason"] == "BUDGET"


def test_retry_after_date():
    """Verify HTTP-date Retry-After headers convert into positive second delays."""
    from email.utils import format_datetime

    from app.providers.jobs.adzuna import retry_after

    delay = retry_after(format_datetime(datetime.now(UTC) + timedelta(seconds=30)))

    assert delay and 28 < delay <= 30


def test_equivalent_titles_preserve_discipline():
    """Verify equivalent_titles accepts matching occupational synonyms and rejects sibling roles."""
    from app.agent.relevance import equivalent_titles

    assert equivalent_titles(
        "Backend engineers",
        [
            "Backend Developer",
            "Software Engineer",
            "Frontend Engineer",
            "Engineer",
        ],
    ) == ["Backend Developer"]
    assert equivalent_titles("Civil Engineer", ["Engineer", "Electrical Engineer"]) == []


async def test_oversized_page_and_safe_fields():
    """Verify page-size row clipping, HTML/email scrubbing, and numeric salary normalization."""
    state, requests = await run(
        [
            [
                job(
                    1,
                    title="<b>Data Analyst</b>",
                    salary_min="90000.00",
                    salary_is_predicted="0",
                    description="Contact test@example.org for details",
                ),
                job(2, salary_is_predicted="maybe"),
                job(3),
            ]
        ],
        target=2,
        limits=SearchLimits(page_size=2),
    )

    assert requests[0].url.params["results_per_page"] == "2"
    assert state["stats"].skipped == 1 and "TRUNCATED" in state["warnings"]

    first = state["candidates"]["p0001"]
    assert first.title == TITLE and "@" not in first.snippet
    assert first.salary_min == "90000" and first.salary_is_predicted is False
    assert state["candidates"]["p0002"].salary_is_predicted is None


async def test_rank_preferences_without_dropping_requirements():
    """A stalled title can widen while required Python and seniority stay mandatory."""
    from app.agent.activity import observing

    request = "Senior Backend Engineer, Bangalore, India. Python required, AWS preferred."
    extract = AsyncMock(
        return_value=output(
            role="Senior Backend Engineer",
            seniority="Senior",
            required_skills=["Python"],
            preferred_skills=["AWS", "python", "Java"],
        )
    )
    select = AsyncMock(
        side_effect=[
            message(call(query="Senior Backend Engineer")),
            message(call(query="Backend Engineer", days=45)),
        ]
    )
    pages = [
        [job(1, title="Senior Backend Engineer", description="AWS")],
        [job(2, title="Junior Backend Engineer", description="Python")],
        [
            job(3, title="Backend Engineer", description="Senior Python"),
            job(4, title="Backend Engineer", description="Senior Python AWS"),
        ],
    ]
    events = {}

    async def observe(kind, payload):
        """Capture the same lifecycle events as the API."""
        events[kind] = payload

    with observing(observe):
        async with mock_client(pages, []) as client:
            graph = build_graph(
                extract,
                markets=MARKETS,
                jobs=provider(client),
                select=select,
                limits=SearchLimits(max_requests=6, page_size=50),
                checkpointer=InMemorySaver(),
            )
            result = await start(graph, bootstrap(HiringRequest(request_text=request, target=2)))
    state = result.values
    assert state["route"] == "analysis_ready"
    assert state["plan"].preferred_skills == ["AWS"]
    assert state["eligible_ids"] == ["p0003", "p0004"]
    assert state["candidates"]["p0003"].skill_spans == {"Python": "Python"}
    assert state["candidates"]["p0004"].skill_spans == {"Python": "Python", "AWS": "AWS"}
    assert events["search_finished"]["exclusions"] == {"skill:Python": 1, "seniority": 1}


def test_preferred_evidence_order_is_stable_across_pages():
    """Default ordering stays unchanged and ranked cursors cannot cross sort modes."""
    from uuid import uuid4

    from app.modules.research.evidence import evidence_page
    from app.modules.research.schemas import EvidenceQuery
    from app.modules.research.service import InvalidInput

    run_id = uuid4()
    index = {
        "items": {
            eid: {"evidence_id": eid, "skill_spans": spans}
            for eid, spans in [("p0001", {}), ("p0002", {"AWS": "AWS"}), ("p0003", {"AWS": "AWS"})]
        }
    }

    def page(**options):
        """Read one item per page."""
        return evidence_page(index, run_id, EvidenceQuery(limit=1, **options), "owner", b"secret")

    assert page().items[0]["evidence_id"] == "p0001"
    first = page(order="relevance")
    assert first.items[0]["evidence_id"] == "p0002"
    second = page(order="relevance", cursor=first.next_cursor)
    assert second.items[0]["evidence_id"] == "p0003"
    last = page(order="relevance", cursor=second.next_cursor)
    assert last.items[0]["evidence_id"] == "p0001"
    assert last.next_cursor is None
    with pytest.raises(InvalidInput):
        page(cursor=first.next_cursor)


async def test_last_request_can_promote_date_only_matches():
    """Expand both remaining windows without another model or provider call."""
    state, requests = await run(
        [[job(1, 55)]], limits=SearchLimits(), target=1, scope=output(candidate_titles=[ALT])
    )
    assert len(requests) == 1
    assert [attempt.days for attempt in state["attempts"]] == [30, 45, 60]
    assert state["stop_reason"] == "TARGET_MET"
    assert state["eligible_ids"] == ["p0001"]


def test_adzuna_assigns_annual_currency_by_country():
    """Verify Adzuna sets market currency and annual period only when pay is present."""
    from app.providers.jobs.adzuna import parse_listing

    in_row = parse_listing(
        job(1, salary_min="1200000", salary_max="3000000", salary_is_predicted="0"),
        country="IN",
    )
    us_row = parse_listing(
        job(2, salary_min="150000", salary_max="200000", salary_is_predicted="0"),
        country="US",
    )
    no_pay = parse_listing(job(3), country="IN")
    unknown_market = parse_listing(
        job(4, salary_min="50000", salary_max="60000", salary_is_predicted="0"),
        country="DE",
    )

    assert in_row and in_row.salary_currency == "INR" and in_row.salary_period == "year"
    assert us_row and us_row.salary_currency == "USD" and us_row.salary_period == "year"
    assert no_pay and no_pay.salary_currency is None and no_pay.salary_period is None
    assert (
        unknown_market
        and unknown_market.salary_currency is None
        and unknown_market.salary_period is None
    )


async def test_conversational_noida_search_uses_equivalent_title_after_empty_page():
    """Use an approved alternative while retaining location and mandatory skills."""
    request = "Find Software Engineering Jobs in Noida with Python experience"
    extract = AsyncMock(
        return_value=output(
            role="Software Engineering Jobs",
            location="Noida",
            locality="Noida",
            required_skills=["Python"],
            candidate_titles=["Civil Engineer"],
        )
    )
    select = AsyncMock(
        side_effect=[
            message(call(query="Software Engineer", where="Noida")),
            message(call(query="Software Developer", where="Noida", days=45)),
        ]
    )
    city = {"area": ["India", "Uttar Pradesh", "Noida"]}
    pages = [
        [],
        [
            job(1, title="Software Engineer II", description="Python", location=city),
            job(2, title="Software Developer", description="Python", location=city),
            job(3, title="Software Developer", location=city),
            job(4, title="Software Developer", description="Python"),
            job(5, title="Civil Engineer", description="Python", location=city),
        ],
    ]
    requests = []
    async with mock_client(pages, requests) as client:
        graph = build_graph(
            extract,
            markets=MARKETS,
            jobs=provider(client),
            select=select,
            limits=LIMITS,
            checkpointer=InMemorySaver(),
        )
        result = await start(graph, bootstrap(HiringRequest(request_text=request, target=2)))
    assert result.values["scope"].role == "Software Engineer"
    assert [r.url.params["what"] for r in requests] == ["Software Engineer", "Software Developer"]
    assert all(r.url.params["where"] == "Noida" for r in requests)
    assert result.values["eligible_ids"] == ["p0001", "p0002"]
    assert result.values["stats"].exclusions == {"role": 1, "location": 1, "skill:Python": 1}


@pytest.mark.parametrize(
    ("phrase", "title", "variant"),
    [
        (
            "Senior Backend Engineering positions",
            "Senior Backend Engineer",
            "Senior Backend Developer",
        ),
        ("jobs for a Software Developer", "Software Developer", "Software Engineer"),
        ("AI engineer openings", "AI engineer", "Artificial Intelligence Engineer"),
        ("Research Scientist jobs", "Research Scientist", None),
        ("Engineering Manager", "Engineering Manager", None),
    ],
)
def test_conversational_titles_keep_level_and_discipline(phrase, title, variant):
    """A fallback cannot replace a discipline with a broader occupation."""
    from app.agent.relevance import canonical_role, equivalent_titles

    assert canonical_role(phrase) == title
    assert equivalent_titles(title, ["Engineer", "Civil Engineer"]) == (
        [variant] if variant else []
    )


async def test_server_retry_recovers_on_same_page(monkeypatch):
    """Retry transient server errors within the existing request budget."""
    sleep = AsyncMock()
    monkeypatch.setattr("app.agent.collection.sleep", sleep)
    state, requests = await run([httpx.Response(503), [job(1)]], target=1)
    assert requests[0].url == requests[1].url
    assert state["stats"].requests == 2
    assert state["eligible_ids"] == ["p0001"]
    sleep.assert_awaited_once()
    assert 2 <= sleep.await_args_list[0].args[0] <= 4
