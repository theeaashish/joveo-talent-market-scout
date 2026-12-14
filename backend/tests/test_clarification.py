import asyncio
import json
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime, timedelta
from multiprocessing import get_context
from unittest.mock import AsyncMock, Mock

import pytest
from intake_cases import CLEAR, MARKETS, bootstrap, output
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from psycopg.conninfo import conninfo_to_dict
from sqlalchemy import text

from app.agent.checkpoints import bootstrap as setup_checkpoints
from app.agent.checkpoints import checkpoint_dsn, open_checkpointer
from app.agent.graph import build_graph, open_graph, pending_clarification, resume, start
from app.agent.prompts.intake import messages
from app.agent.schemas.intake import HiringRequest
from app.core.config import Settings
from app.providers.llm.gemini import Unavailable

ENGINEER = HiringRequest(request_text="Engineer, Texas", work_mode="hybrid", required_skills=[])
TEXAS = output(
    role="Engineer",
    location="Texas",
    country="US",
    locality="Texas",
    geography="region",
    suggestions=[
        {"field": "role", "options": ["Civil engineer", "Electrical engineer", "Other"]},
        {"field": "location", "options": ["Austin", "Houston"]},
    ],
)
AUSTIN = output(role="Civil engineer", location="Austin", locality="Austin", country="US")


def config(run_id: str) -> RunnableConfig:
    """Build a LangGraph RunnableConfig keyed by thread_id."""
    return {"configurable": {"thread_id": run_id}}


def reply(pause, **answers):
    """Construct a clarification response payload for the given pause."""
    return {"kind": "clarification", "pause_id": pause.pause_id, "answers": answers}


async def run_with_saver(request, *responses):
    """Start a durable graph run with InMemorySaver and mocked extractor responses."""
    extract = AsyncMock(side_effect=responses)
    graph = build_graph(extract, markets=MARKETS, checkpointer=InMemorySaver(), pause_ttl_hours=24)
    state = bootstrap(request)
    thread = state["run_id"]
    snapshot = await start(graph, state)

    return graph, thread, extract, snapshot


async def test_clear_durable_graph():
    """Verify a clear request completes on the durable graph without pausing."""
    _, _, extract, snapshot = await run_with_saver(HiringRequest(request_text=CLEAR), output())

    assert pending_clarification(snapshot) is None
    assert snapshot.values["route"] == "plan"
    assert not snapshot.interrupts and not snapshot.next and not snapshot.values["exchanges"]
    extract.assert_awaited_once()


async def test_invalid_submissions_do_not_advance():
    """Verify malformed clarification payloads fail before mutating checkpoint state."""
    graph, thread, extract, snapshot = await run_with_saver(ENGINEER, TEXAS, AUSTIN)
    pause = pending_clarification(snapshot)
    assert pause

    valid = reply(pause, q1="Civil engineer", q2="Austin")
    for invalid in [
        None,
        valid | {"kind": "review"},
        valid | {"pause_id": "stale"},
        valid | {"extra": True},
        reply(pause, q1="Civil engineer"),
        reply(pause, q1="Civil engineer", q2="Austin", q3="extra"),
        *[
            reply(pause, q1=value, q2="Austin")
            for value in (
                "",
                "  ",
                "x" * 241,
                "a\nb",
                1,
                None,
                "Other",
                {"option": "Other"},
                {"option": "Other", "text": " "},
                {"option": "Unknown"},
                {"option": "Civil engineer", "text": "different"},
            )
        ],
    ]:
        with pytest.raises(ValueError):
            await resume(graph, thread, invalid)

    after = await graph.aget_state(config(thread))
    assert after.config == snapshot.config and after.interrupts == snapshot.interrupts
    assert after.values["exchanges"] == []
    extract.assert_awaited_once()

    result = await resume(graph, thread, valid)
    assert result.values["route"] == "plan"

    with pytest.raises(ValueError):
        await resume(graph, thread, valid)

    assert extract.await_count == 2


@pytest.mark.parametrize("specific", [True, False])
async def test_focused_follow_up_preserves_resolved_fields(specific):
    """Verify second-round follow-ups target only unresolved fields and retain prior answers."""
    second = AUSTIN | {
        "suggestions": [{"field": "role", "options": ["Bridge engineer", "Civil engineer"]}]
    }
    graph, thread, extract, first = await run_with_saver(
        ENGINEER, TEXAS, second, output(role="Civil engineer", work_mode="remote")
    )
    pause = pending_clarification(first)
    assert pause

    vague = reply(pause, q1="anything", q2={"option": "Austin"})
    follow_up = await resume(graph, thread, vague)
    next_pause = pending_clarification(follow_up)

    assert next_pause and next_pause.pause_id != pause.pause_id
    assert follow_up.interrupts[0].id != first.interrupts[0].id
    (question,) = next_pause.questions
    assert question.id == "q3" and question.field == "role"
    assert question.text != pause.questions[0].text
    assert question.options == ["Bridge engineer", "Civil engineer", "Other"]
    assert follow_up.values["scope"].role == "Engineer"

    with pytest.raises(ValueError):
        await resume(graph, thread, vague)

    answer = "Civil engineer" if specific else "whatever"
    result = await resume(graph, thread, reply(next_pause, q3=answer))
    state = result.values

    assert pending_clarification(result) is None
    assert state["scope"].location == "Austin" and state["scope"].country == "US"
    assert state["scope"].work_mode == "hybrid"
    assert state["request"] == ENGINEER
    assert len(state["exchanges"]) == 2
    assert len(state["intake_attempts"]) == extract.await_count == 3

    context = extract.await_args_list[-1].args[0]
    sent = json.loads(messages(context, False)[1][1])
    assert sent["answers"] == [{"role": "anything", "location": "Austin"}, {"role": answer}]

    if specific:
        assert state["route"] == "plan" and state["scope"].role == "Civil engineer"
    else:
        assert state["route"] == "stop" and state["problem"].code == "NEEDS_REVISION"
        assert "role" in state["problem"].message and "location" not in state["problem"].message


async def test_no_room_for_two_unresolved_questions():
    """Verify two remaining unresolved questions after round one terminate with NEEDS_REVISION."""
    graph, thread, _, snapshot = await run_with_saver(ENGINEER, TEXAS, TEXAS)
    result = await resume(
        graph, thread, reply(pending_clarification(snapshot), q1="whatever", q2="anything")
    )

    assert result.values["problem"].code == "NEEDS_REVISION"
    assert len(result.values["exchanges"]) == 1 and not result.interrupts


async def test_explicit_statewide_and_human_time(monkeypatch):
    """Verify explicit statewide answers resolve geography and exclude human wait time."""
    clock = iter([0, 1, 3, 100000, 100001, 100004])
    monkeypatch.setattr("app.agent.nodes.intake.monotonic", lambda: next(clock))
    graph, thread, _, snapshot = await run_with_saver(
        HiringRequest(request_text="Data Analyst, Texas"),
        TEXAS | {"role": "Data Analyst"},
        TEXAS | {"role": None, "location": None},
    )
    pause = pending_clarification(snapshot)
    assert pause and len(pause.questions) == 1
    assert "All of Texas" in pause.questions[0].options

    result = await resume(graph, thread, reply(pause, q1="the whole state"))
    assert result.values["scope"].geography == "statewide"
    assert result.values["scope"].role == "Data Analyst"
    assert result.values["active_seconds"] == 7


async def test_malformed_suggestions_fall_back_without_repair():
    """Verify invalid model suggestions fall back to default options without a retry."""
    _, _, extract, first = await run_with_saver(
        ENGINEER, TEXAS | {"suggestions": [{"field": "role", "options": [""]}]}
    )
    pause = pending_clarification(first)

    assert pause
    assert "Civil engineer" in pause.questions[0].options
    assert pause.questions[1].options == ["All of Texas", "Other"]
    extract.assert_awaited_once()


async def test_active_budget_carries_over_to_retries(monkeypatch):
    """Verify accumulated active time prevents retries that would exceed the time budget."""
    clock = Mock(return_value=0)
    monkeypatch.setattr("app.agent.nodes.intake.monotonic", clock)

    async def extract(context, model, correction):
        """Return TEXAS on the first turn, then raise a long retryable failure on resume."""
        if not context.exchanges:
            clock.return_value += 20
            return TEXAS
        raise Unavailable(460)

    graph = build_graph(extract, markets=MARKETS, checkpointer=InMemorySaver())
    initial = bootstrap(ENGINEER)
    first = await start(graph, initial)
    pause = pending_clarification(first)

    clock.return_value += 100000
    result = await resume(graph, initial["run_id"], reply(pause, q1="Civil engineer", q2="Austin"))

    assert result.values["problem"].code == "BUDGET_EXHAUSTED"
    assert result.values["active_seconds"] == 20
    assert len(result.values["intake_attempts"]) == 2


async def test_expired_pause_rejects_resume(monkeypatch):
    """Verify resuming an expired clarification pause raises ValueError before extraction."""
    graph, thread, extract, snapshot = await run_with_saver(ENGINEER, TEXAS)
    pause = pending_clarification(snapshot)
    assert pause and pause.expires_at

    future = datetime.now(UTC) + timedelta(days=2)
    clock = Mock(wraps=datetime)
    clock.now.return_value = future
    monkeypatch.setattr("app.agent.graph.datetime", clock)

    with pytest.raises(ValueError, match="expired"):
        await resume(graph, thread, reply(pause, q1="Civil engineer", q2="Austin"))

    extract.assert_awaited_once()


async def test_third_question_is_deferred_until_the_second_round():
    """Verify a third issue is deferred to round two and preserves structured overrides."""
    graph, thread, extract, first = await run_with_saver(
        ENGINEER,
        TEXAS | {"incompatible": ["work_mode"]},
        AUSTIN | {"incompatible": ["work_mode"]},
        output(work_mode="remote", ambiguous_role=True),
    )
    second = await resume(
        graph, thread, reply(pending_clarification(first), q1="Civil engineer", q2="Austin")
    )
    pause = pending_clarification(second)
    assert pause and [(q.id, q.field) for q in pause.questions] == [("q3", "work_mode")]

    final = await resume(graph, thread, reply(pause, q3={"option": "Any"}))
    assert final.values["route"] == "plan"
    assert final.values["scope"].work_mode == "any"
    assert final.values["scope"].role == "Civil engineer"
    assert final.values["request"].work_mode == "hybrid"
    assert final.values["scope"].overrides["work_mode"] == "hybrid"
    assert extract.await_count == 3


async def test_explicit_currency_wins_over_model_drift():
    """Verify an explicit currency clarification wins over conflicting model output."""
    graph, thread, _, first = await run_with_saver(
        HiringRequest(request_text=CLEAR + " in dollars"),
        output(prose_conflicts=["currency"]),
        output(currency="INR"),
    )
    pause = pending_clarification(first)
    assert pause and "USD" in pause.questions[0].options

    final = await resume(graph, thread, reply(pause, q1={"option": "USD"}))
    decision = final.values["scope"].currency_decision

    assert decision.selected == "USD" and decision.origin == "clarification"
    assert decision.native == "INR" and decision.mismatch


async def test_unsupported_clarified_location():
    """Verify clarifying an unsupported market terminates with UNSUPPORTED_MARKET."""
    graph, thread, _, first = await run_with_saver(
        HiringRequest(role="Data Analyst"),
        output(role=None, location=None, locality=None, country=None, geography="missing"),
        output(role=None, location="Paris, France", locality="Paris", country="FR"),
    )
    result = await resume(graph, thread, reply(pending_clarification(first), q1="Paris, France"))

    assert result.values["problem"].code == "UNSUPPORTED_MARKET"
    assert not result.interrupts


async def test_reassessment_failure_keeps_previous_scope_and_answers():
    """Verify failed reassessment retains the prior scope and recorded exchanges."""
    graph, thread, extract, first = await run_with_saver(ENGINEER, TEXAS, {}, {})
    result = await resume(
        graph, thread, reply(pending_clarification(first), q1="Civil engineer", q2="Austin")
    )

    assert result.values["problem"].code == "MODEL_UNAVAILABLE"
    assert result.values["scope"] == first.values["scope"]
    assert len(result.values["exchanges"]) == 1
    assert len(result.values["intake_attempts"]) == extract.await_count == 3


async def test_region_clarification_inherits_inferred_country_for_city_choice():
    """Verify selecting a bare city name after a region prompt resolves without a second round."""
    graph, thread, _, first = await run_with_saver(
        HiringRequest(request_text="research about the jobs in texas"),
        output(
            role="jobs",
            location="texas",
            locality=None,
            country=None,
            geography="region",
            ambiguous_role=False,
            suggestions=[
                {"field": "role", "options": ["Software Engineer", "Data Analyst"]},
                {"field": "location", "options": ["Austin", "Dallas", "Houston", "San Antonio"]},
            ],
        ),
        output(
            role="Software Engineer",
            location="San Antonio",
            locality="San Antonio",
            country=None,
            geography="city",
        ),
    )
    pause = pending_clarification(first)
    assert pause and [q.field for q in pause.questions] == ["role", "location"]

    final = await resume(
        graph,
        thread,
        reply(pause, q1="Software Engineer", q2="San Antonio"),
    )
    assert pending_clarification(final) is None
    assert final.values["route"] == "plan"
    scope = final.values["scope"]
    assert scope.role == "Software Engineer"
    assert scope.location == "San Antonio"
    assert scope.country == "US"
    assert scope.region == "texas"


def test_checkpoint_dsn():
    """Verify checkpoint_dsn maps asyncpg TLS options and rejects conflicting dbname."""
    dsn = checkpoint_dsn(
        "postgresql+asyncpg://a%40b:p%27%5Cx@localhost:5543/app_test?ssl=verify-full"
    )
    params = conninfo_to_dict(dsn)

    assert params["user"] == "a@b" and params["password"] == "p'\\x"
    assert params["sslmode"] == "verify-full" and params["dbname"] == "app_test"
    assert params["options"] == "-c search_path=langgraph"

    with pytest.raises(ValueError):
        checkpoint_dsn("postgresql+asyncpg://localhost/app_test?dbname=app")


def pause_in_process(url, state):
    """Start a persistent graph run in a child process and return its first interrupt."""

    async def run():
        """Open the PostgreSQL graph, start the run, and return the pause interrupt."""
        extract = AsyncMock(return_value=TEXAS)
        settings = Settings(DATABASE_URL=url, PAUSE_TTL_HOURS=24)

        from app.providers.llm.budget import Limiter, ModelLimits

        limiter = Limiter(ModelLimits(recent_unknown=False))
        async with open_graph(settings, extract, markets=MARKETS, limiter=limiter) as graph:
            snapshot = await start(graph, state)
            extract.assert_awaited_once()
            return snapshot.interrupts[0]

    return asyncio.run(run())


async def test_postgres_restart(test_engine):
    """Verify a paused run survives process restart using PostgreSQL checkpoints."""
    # The fixture verifies both the configured and connected test database names.
    url = test_engine.url.render_as_string(hide_password=False)
    await setup_checkpoints(url)
    await setup_checkpoints(url)

    async with test_engine.connect() as conn:
        assert await conn.scalar(text("SELECT to_regclass('langgraph.checkpoints') IS NOT NULL"))
        assert await conn.scalar(text("SELECT to_regclass('public.checkpoints') IS NULL"))

    state = bootstrap(ENGINEER, saved="INR")
    thread = state["run_id"]

    try:
        with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as pool:
            original = await asyncio.get_running_loop().run_in_executor(
                pool, pause_in_process, url, state
            )

        extract = AsyncMock(return_value=AUSTIN)
        settings = Settings(DATABASE_URL=url, PAUSE_TTL_HOURS=24)

        async with open_graph(settings, extract, markets=MARKETS) as graph:
            with pytest.raises(ValueError, match="already exists"):
                await start(graph, state)

            snapshot = await graph.aget_state(config(thread))
            assert snapshot.interrupts == (original,)

            pause = pending_clarification(snapshot)
            assert pause and pause.expires_at

            role, location = pause.questions
            assert role.options == ["Civil engineer", "Electrical engineer", "Other"]
            assert location.options == ["All of Texas", "Austin", "Houston", "Other"]
            extract.assert_not_awaited()

            payload = reply(
                pause, q1={"option": "Civil engineer"}, q2={"option": "Other", "text": " Austin "}
            )
            result = await resume(graph, thread, payload)
            extract.assert_awaited_once()

            assert result.values["run_id"] == thread and result.values["route"] == "plan"
            assert result.values["request"].model_fields_set == ENGINEER.model_fields_set
            assert result.values["defaults"].currency == "INR"

            (exchange,) = result.values["exchanges"]
            assert exchange.questions == pause.questions
            assert exchange.answers == {"q1": "Civil engineer", "q2": "Austin"}

            scope = result.values["scope"]
            assert (scope.role, scope.location) == ("Civil engineer", "Austin")
            assert scope.provenance["role"] == scope.provenance["location"] == "clarification"
            assert scope.provenance["required_skills"] == "structured"
    finally:
        async with open_checkpointer(url) as saver:
            await saver.adelete_thread(thread)


@pytest.mark.parametrize("place", ["Sillicon Valley", "Silicon Valley"])
async def test_valley_is_not_a_state(place):
    """A metro area must resolve to an explicit city before searching."""
    graph, thread, _, first = await run_with_saver(
        HiringRequest(request_text=f"AI engineer jobs in {place}"),
        output(
            role="AI engineer jobs",
            location=place,
            locality=place,
            country="US",
            geography="statewide",
        ),
        output(role=None, location="San Jose, California", locality="San Jose", country="US"),
    )
    pause = pending_clarification(first)
    assert pause
    assert "Silicon Valley" in pause.questions[0].text
    assert "All of Silicon Valley" not in pause.questions[0].options
    result = await resume(graph, thread, reply(pause, q1="San Jose, California"))
    scope = result.values["scope"]
    assert (scope.location, scope.region, scope.geography) == ("San Jose", "California", "city")
    assert scope.role == "AI engineer"
