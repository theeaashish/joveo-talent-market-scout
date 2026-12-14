from decimal import Decimal

import pytest
from market_cases import FIVE, LARGE, run

pytestmark = pytest.mark.usefixtures("fixed_reference")


@pytest.mark.parametrize("size", [1, 2, 3, 4, 20])
async def test_five(size):
    """Verify five-ad metrics, pay quartiles, skill grouping, and brief across batch sizes."""
    state = await run(FIVE, batch_size=size)
    brief = state["result"]
    m = brief.metrics

    assert (m.n, m.a, m.k, m.h, m.f, m.r, m.j, m.l) == (5, 5, 5, 5, 2, 2, 1, 2)
    assert [(e.name, e.count) for e in m.employers] == [("Atlas", 2), ("Birch", 1), ("Cedar", 1)]
    assert m.missing_employers == 1
    assert {s.name: s.count for s in m.skills} == {
        "PostgreSQL": 2,
        "SQL": 2,
        "NoSQL": 1,
        "Python": 1,
    }
    assert (m.d, m.c, m.disclosure) == (4, 4, Decimal("80.0"))
    assert (m.q1, m.median, m.q3) == (58000, 70000, 85000)
    assert brief.recommendations.band is None
    assert (brief.outlook.label, brief.outlook.basis) == ("Competitive", "planning_assumption")
    assert state["facts"].index["skill.postgresql"].support_ids == ["p0001", "p0002"]
    assert "80.0%" in state["markdown"]


@pytest.mark.parametrize("size", [12, 20])
async def test_large(size):
    """Verify 201-ad deduplication, quartile calculation, and batch counts for sizes 12 and 20."""
    state = await run([LARGE[0], *LARGE], target=201, batch_size=size)
    m = state["result"].metrics

    assert (m.n, m.a, m.d, m.c, m.disclosure) == (201, 201, 201, 201, 100)
    assert (m.q1, m.median, m.q3) == (55000, 60000, 65000)
    assert [(s.name, s.count) for s in m.skills] == [("PostgreSQL", 201), ("Python", 101)]
    assert len(state["batches"]) == (11 if size == 20 else 17)
    assert state["stats"].duplicates == 1


async def test_empty_and_no_pay():
    """Verify empty searches skip analysis and unverified predicted pay reports no median."""
    from unittest.mock import AsyncMock

    analyse = AsyncMock()
    compose = AsyncMock()
    state = await run([], analyse=analyse, compose=compose)

    assert state["result"].kind == "no_evidence"
    assert "outlook" not in state["result"].model_dump()
    assert "No eligible adverts" in state["markdown"]
    analyse.assert_not_called()
    compose.assert_not_called()

    state = await run(FIVE[-1:])

    assert state["result"].metrics.d == state["result"].metrics.c == 0
    assert state["result"].metrics.median is None
    assert "No verified comparable" in state["markdown"]


async def test_partial_and_no_analysis():
    """Verify partial batch failure degrades gracefully while total failure stops with error."""
    from unittest.mock import AsyncMock

    from market_cases import extract_ads

    from app.providers.llm.gemini import Unavailable

    async def partial(prompt, model):
        """Simulate a timeout on batch containing p0004 while succeeding on others."""
        if "p0004" in prompt[-1][1]:
            raise TimeoutError

        return await extract_ads(prompt, model)

    state = await run(FIVE, batch_size=3, analyse=partial)
    m = state["result"].metrics

    assert (m.n, m.a, m.d, m.c) == (5, 3, 4, 4)
    assert state["result"].run_notes.failed == {"b002": ["p0004", "p0005"]}
    assert state["outcomes"]["b002"].attempts == 2
    assert "MISSING_ANALYSIS" in state["facts"].index["skill.sql"].reasons
    assert state["facts"].index["skill.sql"].base_ids == ["p0001", "p0002", "p0003"]

    denial = AsyncMock(side_effect=Unavailable())
    state = await run(FIVE, analyse=denial)

    assert state["problem"].code == "ANALYSIS_FAILED" and "result" not in state
    denial.assert_awaited_once()


async def test_foreign_repeated_invented_and_omitted_rows():
    """Verify row validation keeps only grounded unique rows and triggers fallback repair."""
    from market_cases import extract_ads

    from app.providers.llm.gemini import FALLBACK, PRIMARY

    async def malformed(prompt, model):
        """Return duplicate, ungrounded, foreign, and incomplete rows for testing."""
        a, b, c, d, e = (await extract_ads(prompt, model))["rows"]

        return {
            "rows": [
                a,
                b,
                b,
                c | {"pay": "USD 500000/year"},
                d | {"employer": "Elsewhere"},
                e | {"evidence_id": "outside"},
                {"evidence_id": "p0005"},
            ]
        }

    state = await run(FIVE, analyse=malformed, fallback_verified=True)

    assert [c.model for c in state["usage"][-2:]] == [PRIMARY, FALLBACK]
    assert state["result"].metrics.a == 1
    assert state["outcomes"]["b001"].failed == ["p0002", "p0003", "p0004", "p0005"]


async def test_budget_skips_remaining_batches():
    """Verify tight generation limits skip remaining batches or fall back during composition."""
    from unittest.mock import AsyncMock

    from app.providers.llm.budget import Limiter, ModelLimits

    for limit in [2, 3, 4]:
        compose = AsyncMock()
        limiter = Limiter(ModelLimits(generations=limit, recent_unknown=False))
        state = await run(FIVE, batch_size=3, compose=compose, limiter=limiter)

        assert len(state["usage"]) == limiter.used == limit
        compose.assert_not_called()

        if limit == 2:
            assert state["problem"].code == "BUDGET_EXHAUSTED" and "result" not in state
        else:
            n = state["result"].run_notes
            assert n.a == (3 if limit == 3 else 5)
            assert n.skipped == ({"b002": ["p0004", "p0005"]} if limit == 3 else {})
            assert n.fallback and "DRAFT_BUDGET_EXHAUSTED" in n.warnings


async def test_selection_and_schema_round_trip():
    """Verify composition repair fallback, JSON round-trip, and MarketBrief invariants."""
    import json
    from unittest.mock import AsyncMock

    from app.agent.report import markdown
    from app.agent.schemas.report import MarketBrief

    invalid = AsyncMock(return_value={"lead": "bad", "title": "VP", "salary": 1000000})
    state = await run(FIVE, compose=invalid)

    assert invalid.await_count == 2
    result = state["result"]
    assert result.run_notes.fallback
    assert MarketBrief.model_validate_json(result.model_dump_json()) == result
    assert markdown(result) == state["markdown"]

    for field in ["support", "reference", "quartiles", "dimension", "summary", "outlook", "extra"]:
        doc = result.model_dump(mode="json")

        if field == "support":
            doc["insights"][0]["support_count"] += 1
        elif field == "reference":
            doc["summary"][0]["fact_ids"] = ["foreign"]
        elif field == "quartiles":
            doc["metrics"]["q1"] = "90000"
        elif field == "dimension":
            doc["insights"] = [i for i in doc["insights"] if i["dimension"] != "skills"]
        elif field == "summary":
            doc["summary"] *= 2
        elif field == "outlook":
            doc["outlook"]["label"] = "Impossible"
        else:
            doc["claim"] = "invented"

        with pytest.raises(ValueError):
            MarketBrief.model_validate_json(json.dumps(doc))


async def test_native_schemas_and_tie_order(monkeypatch):
    """Verify native Gemini schemas, usage tracking, and tie-breaking skill order."""
    import json
    from unittest.mock import AsyncMock

    from google.genai.models import AsyncModels
    from google.genai.types import GenerateContentResponse
    from market_cases import extract_ads
    from pydantic import SecretStr

    from app.providers.llm.gemini import gemini_analysis, gemini_composer

    async def generate(**kwargs):
        """Mock Gemini native structured JSON calls for analysis and brief composition."""
        config = kwargs["config"]
        assert not config.tools
        assert config.http_options.retry_options.attempts == 1
        assert config.response_mime_type == "application/json"

        prompt = kwargs["contents"][-1].parts[0].text
        data = json.loads(prompt)

        if "ads" in data:
            assert config.max_output_tokens == 8192
            assert "as_of" not in data
            for ad in data["ads"]:
                assert not {"created", "bounds", "predicted", "currency", "period"} & ad.keys()
            assert "maxItems" not in config.response_json_schema["properties"]["rows"]
            payload = await extract_ads([("human", prompt)], "fixture")
        else:
            assert "snippet" not in prompt and "p0001" not in prompt
            assert config.max_output_tokens == 1024
            supporting = [f["id"] for f in data["facts"] if f["id"] != "pay"]
            skills = data["skills"]
            payload = dict(
                lead="pay",
                supporting=supporting,
                title="title.1",
                skills=[skills[1], skills[0], *skills[2:]],
            )

        return GenerateContentResponse.model_validate(
            {
                "candidates": [
                    {
                        "finish_reason": "STOP",
                        "content": {"role": "model", "parts": [{"text": json.dumps(payload)}]},
                    }
                ],
                "usage_metadata": {
                    "prompt_token_count": 123,
                    "candidates_token_count": 80,
                    "total_token_count": 203,
                },
            }
        )

    mock = AsyncMock(side_effect=generate)
    monkeypatch.setattr(AsyncModels, "generate_content", mock)

    key = SecretStr("offline")
    state = await run(FIVE, analyse=gemini_analysis(key), compose=gemini_composer(key))

    assert mock.await_count == 2
    assert state["usage"][-1].input_tokens == 123

    brief = state["result"]
    assert not brief.run_notes.fallback and brief.insights[0].id == "pay"
    assert brief.recommendations.skills[:2] == ["SQL", "PostgreSQL"]


@pytest.mark.parametrize("rows", [FIVE, []], ids=["brief", "empty"])
async def test_terminal_checkpoint(rows, test_engine):
    """Verify completed MarketBrief and NoEvidence runs persist and reload identically."""
    from unittest.mock import AsyncMock

    from app.agent.checkpoints import bootstrap, open_checkpointer
    from app.agent.graph import build_graph
    from app.agent.report import markdown

    url = test_engine.url.render_as_string(hide_password=False)
    await bootstrap(url)

    async with open_checkpointer(url) as saver:
        state = await run(rows, saver=saver)

    async with open_checkpointer(url) as saver:
        try:
            calls = AsyncMock()
            graph = build_graph(calls, markets={"US": "USD"}, checkpointer=saver)
            saved = await graph.aget_state({"configurable": {"thread_id": state["run_id"]}})

            assert saved.values == state
            assert markdown(saved.values["result"]) == state["markdown"]
            calls.assert_not_called()
        finally:
            await saver.adelete_thread(state["run_id"])


async def test_partition_limits_and_reducer():
    """Verify batch partitioning caps, oversized snippet span packing, and combine reducer."""
    from app.agent.analysis import merge_rows
    from app.agent.prompts.analysis import messages, model_row, partition
    from app.agent.schemas.analysis import BatchExtraction, combine
    from app.providers.llm.budget import encoded, estimate

    state = await run(FIVE)
    outcomes = state["outcomes"]

    assert combine(outcomes, outcomes) == outcomes

    with pytest.raises(ValueError):
        combine(outcomes, {"b001": outcomes["b001"].model_copy(update={"attempts": 2})})

    with pytest.raises(ValueError):
        merge_rows(state["eligible_ids"], state["batches"], {})

    plan = state["plan"]
    base = state["candidates"]["p0001"]

    for count in [0, 1, 20, 21, 199, 200, 201, 300]:
        posts = {str(i): base.model_copy(update={"evidence_id": str(i)}) for i in range(count)}
        batches = partition(plan, posts, list(posts))

        assert len(batches) == (count + 19) // 20
        assert [i for b in batches for i in b.ids] == sorted(posts)

    text = "開発者 " * 800 + "Salary USD 75,000/year " + "業務 " * 600 + "Skills required: Java"
    posts = {
        str(i): base.model_copy(update={"snippet": text, "evidence_id": str(i)}) for i in range(20)
    }
    batches = partition(plan, posts, list(posts))

    assert len(batches) > 1

    for batch in batches:
        assert batch.truncated == batch.ids
        ads = [model_row(posts[i]) for i in batch.ids]
        prompt = messages(plan, ads, True)

        assert estimate(prompt, BatchExtraction) <= batch.tokens <= 20000
        assert len(encoded(prompt).encode()) <= 96000

        for ad in ads:
            assert len(encoded(ad).encode()) <= 4000
            spans = ad["spans"]
            assert any("USD 75,000" in s["text"] for s in spans)
            assert any("Java" in s["text"] for s in spans)

            for span in spans:
                assert text.startswith(span["text"], span["start"])


async def test_disconnect_after_generation_never_replays(test_engine):
    """Verify PostgreSQL disconnect after analysis generation prevents duplicate replay."""
    from unittest.mock import AsyncMock

    import psycopg
    from intake_cases import bootstrap as initial_state
    from market_cases import extract_ads

    from app.agent.checkpoints import bootstrap, open_checkpointer
    from app.agent.graph import build_graph, start
    from app.agent.schemas.intake import HiringRequest

    url = test_engine.url.render_as_string(hide_password=False)
    await bootstrap(url)
    thread = None

    async with open_checkpointer(url) as saver:

        async def disconnect(prompt, model):
            """Generate one batch response then close the saver connection."""
            response = await extract_ads(prompt, model)
            async with saver.lock:
                await saver.conn.close()

            return response

        generate = AsyncMock(side_effect=disconnect)
        initial = initial_state(HiringRequest(request_text="Data Analyst, Austin, US"))
        thread = initial["run_id"]

        with pytest.raises(psycopg.Error):
            await run(FIVE, saver=saver, analyse=generate, initial=initial)

    async with open_checkpointer(url) as reopened:
        try:
            graph = build_graph(AsyncMock(), markets={"US": "USD"}, checkpointer=reopened)
            saved = await graph.aget_state({"configurable": {"thread_id": thread}})

            assert not saved.values.get("result")

            with pytest.raises(ValueError, match="already exists"):
                await start(graph, initial)

            generate.assert_awaited_once()
        finally:
            await reopened.adelete_thread(thread)


async def test_clarification_to_report_and_escaping():
    """Verify end-to-end clarification through report generation with Markdown escaping."""
    from unittest.mock import AsyncMock

    from intake_cases import MARKETS, bootstrap, output
    from langchain_core.messages import AIMessage
    from langgraph.checkpoint.memory import InMemorySaver
    from market_cases import Jobs, extract_ads

    from app.agent.graph import build_graph, pending_clarification, resume, start
    from app.agent.schemas.intake import HiringRequest

    initial = bootstrap(HiringRequest(request_text="Data Analyst, Texas", target=5))
    turns = AsyncMock(
        side_effect=[
            output(location="Texas", locality="Texas", country="US", geography="region"),
            output(role=None, location="Austin", locality="Austin", country="US"),
        ]
    )
    call = dict(
        name="search_jobs",
        args=dict(query="Data Analyst", country="US", where="Austin", days=30),
        id="one",
    )
    select = AsyncMock(return_value=AIMessage(content="", tool_calls=[call]))
    rows = [FIVE[0].model_copy(update={"company": "[click](javascript:alert) <img>"}), *FIVE[1:]]
    graph = build_graph(
        turns,
        markets=MARKETS,
        jobs=Jobs(rows),
        select=select,
        analyse=extract_ads,
        checkpointer=InMemorySaver(),
    )

    pause = pending_clarification(await start(graph, initial))
    assert pause
    select.assert_not_called()

    state = (
        await resume(
            graph,
            initial["run_id"],
            dict(kind=pause.kind, pause_id=pause.pause_id, answers={"q1": "Austin, Texas, US"}),
        )
    ).values
    text = state["markdown"]

    assert state["result"].run_notes.exchanges == state["exchanges"]
    assert pause.questions[0].text in text and "Austin, Texas, US" in text
    assert "[click](" not in text and "<img>" not in text
    assert len(state["usage"]) == 4


def test_batch_size_is_enforced_locally_only():
    """The nested Gemini grammar must not expand twenty copies of the posting schema."""
    from pydantic import ValidationError

    from app.agent.schemas.analysis import BatchExtraction
    from app.providers.llm.gemini import response_schema

    wire = response_schema(BatchExtraction)
    assert isinstance(wire, dict)
    assert "maxItems" not in wire["properties"]["rows"]
    assert wire["properties"]["rows"]["type"] == "array"
    assert "items" in wire["properties"]["rows"]
    assert BatchExtraction.model_json_schema()["properties"]["rows"]["maxItems"] == 20
    row = dict(
        evidence_id="p0001",
        employer=None,
        recency=None,
        pay=None,
        period=None,
        currency=None,
        work_mode=None,
        skills=[],
    )
    with pytest.raises(ValidationError):
        BatchExtraction.model_validate({"rows": [row] * 21})


async def test_schema_rejection_stops_analysis_without_spending_more_calls():
    """Rejecting a shared response schema is permanent for this run, unlike a quota wait."""
    from unittest.mock import AsyncMock

    from google.genai.errors import ClientError
    from structlog.testing import capture_logs

    from app.providers.llm.gemini import SchemaRejected, provider_failure

    cause = ClientError(
        400,
        {
            "error": {
                "code": 400,
                "status": "INVALID_ARGUMENT",
                "message": "The specified schema has too many states. PRIVATE",
            }
        },
    )
    error = RuntimeError("wrapped")
    error.__cause__ = cause
    with capture_logs() as logs:
        failure = provider_failure(error)
    assert isinstance(failure, SchemaRejected)
    assert logs[0]["reason"] == "schema_complexity"
    assert "PRIVATE" not in str(logs)

    generate = AsyncMock(side_effect=failure)
    state = await run(FIVE, batch_size=2, analyse=generate)
    generate.assert_awaited_once()
    assert state["problem"].code == "ANALYSIS_FAILED"
    assert "response format" in state["problem"].message
    assert "BUDGET_EXHAUSTED" not in state["warnings"]
    assert state["outcomes"]["b001"].failed == ["p0001", "p0002"]
    assert state["outcomes"]["b002"].skipped == ["p0003", "p0004"]
    assert state["outcomes"]["b003"].skipped == ["p0005"]
