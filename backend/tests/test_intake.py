from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from google.genai.models import AsyncModels
from google.genai.types import GenerateContentResponse
from pydantic import SecretStr, ValidationError

from app.agent.graph import build_graph
from app.agent.schemas.intake import ExtractedScope, HiringRequest, PreferenceSnapshot
from app.agent.state import IntakeInput
from app.providers.llm.gemini import FALLBACK, PRIMARY, Unavailable, gemini_extractor

MARKETS = {"IN": "INR", "US": "USD"}
CLEAR = "Data Analyst, Bangalore, India"


def output(**changes):
    """Build a baseline valid extracted scope dictionary with optional overrides."""
    return (
        dict(
            role="Data Analyst",
            location="Bangalore, India",
            locality="Bangalore",
            geography="city",
            country="IN",
            seniority=None,
            work_mode=None,
            required_skills=None,
            currency=None,
            candidate_titles=[],
            incompatible=[],
            ambiguous_role=False,
            prose_conflicts=[],
        )
        | changes
    )


def bootstrap(request: HiringRequest, saved: str | None = None) -> IntakeInput:
    """Construct an initial IntakeInput state for running the intake graph."""
    return IntakeInput(
        run_id=str(uuid4()),
        schema_version=1,
        policy_version=1,
        request=request,
        defaults=PreferenceSnapshot(currency=saved),
    )


async def run(request, *responses, saved=None, fallback=False):
    """Run the intake graph with mocked extractor responses and assert call count."""
    extract = AsyncMock(side_effect=responses)
    graph = build_graph(extract, markets=MARKETS, fallback_verified=fallback)
    result = await graph.ainvoke(bootstrap(request, saved))
    assert extract.await_count == len(responses)
    return result


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"target": 50},
        {"role": " "},
        {"location": None},
        {"role": "a\nb"},
        {"role": "x", "extra": 1},
        {"role": "x", "review_plan": 1},
        {"role": "x", "target": True},
        {"role": "x", "target": 301},
        {"role": "x", "required_skills": [""]},
        {"role": "x", "currency": "usd"},
        {"role": "x", "currency": "ZZZ"},
        {"request_text": "contact x@example.com"},
    ],
)
def test_request_contract(body):
    """Verify invalid HiringRequest payloads raise ValidationError."""
    with pytest.raises(ValidationError):
        HiringRequest.model_validate(body)


async def test_clear():
    """Verify a clear natural-language request routes to plan with correct provenance."""
    request = HiringRequest(
        request_text="I want to hire senior backend engineers in Bangalore "
        "with Python experience. Show compensation in INR.",
        work_mode="hybrid",
    )
    result = await run(
        request,
        output(
            role="backend engineers",
            location="Bangalore",
            seniority="senior",
            required_skills=["Python"],
            currency="INR",
        ),
        saved="USD",
    )
    assert result["route"] == "plan" and result["questions"] == []
    scope = result["scope"]
    assert (scope.role, scope.seniority, scope.location) == (
        "backend engineers",
        "senior",
        "Bengaluru",
    )
    assert scope.required_skills == ["Python"] and scope.work_mode == "hybrid"
    assert scope.currency_decision.selected == "INR"
    assert scope.provenance["currency"] == "prose"
    assert result["defaults"].currency == "USD"


@pytest.mark.parametrize(
    ("role", "geo", "expected"),
    [
        ("Engineer", "region", ["role", "location"]),
        ("Engineer", "city", ["role"]),
        ("Data Analyst", "region", ["location"]),
        ("Data Analyst", "statewide", []),
        (None, "city", ["role"]),
        ("Data Analyst", "missing", ["location"]),
    ],
)
async def test_structured(role, geo, expected):
    """Verify structured-only requests detect missing or ambiguous role and location."""
    place = {"region": "Texas", "city": "Austin", "statewide": "all of Texas", "missing": None}[geo]
    request = HiringRequest.model_validate(
        {k: v for k, v in dict(role=role, location=place, work_mode="remote").items() if v}
    )
    result = await run(
        request,
        output(
            role=None,
            location=None,
            geography=geo,
            locality="Texas" if geo == "statewide" else place,
            country="US" if place else None,
        ),
    )
    assert result["route"] == ("clarify" if expected else "plan")
    assert [q.field for q in result["questions"]] == expected
    if geo == "region":
        assert "Texas" in result["questions"][-1].text


async def test_override():
    """Verify structured fields take precedence over prose and record overrides."""
    request = HiringRequest(
        request_text=CLEAR + " remote with Python in INR",
        location="Austin",
        currency="EUR",
        work_mode="any",
        required_skills=[],
    )
    result = await run(
        request,
        output(
            country="US",
            locality="Austin",
            currency="INR",
            work_mode="remote",
            required_skills=["Python"],
            prose_conflicts=["location"],
        ),
        saved="USD",
    )
    scope = result["scope"]
    assert result["route"] == "plan"
    assert scope.location == "Austin" and scope.country == "US"
    assert scope.required_skills == [] and scope.work_mode == "any"
    assert scope.currency_decision.selected == "EUR" and scope.currency_decision.mismatch
    assert scope.overrides == dict(
        location="Bangalore, India", currency="INR", work_mode="remote", required_skills=["Python"]
    )
    assert result["request"] == request


async def test_conflict_and_unsupported():
    """Verify prose conflicts route to clarify and unsupported markets route to stop."""
    request = HiringRequest(request_text=CLEAR + " or Austin")
    result = await run(request, output(prose_conflicts=["location"]))
    assert result["route"] == "clarify"
    assert [q.field for q in result["questions"]] == ["location"]
    result = await run(
        HiringRequest(request_text=CLEAR, location="Paris, France"),
        output(country="FR", locality="Paris"),
    )
    assert result["route"] == "stop" and result["problem"].code == "UNSUPPORTED_MARKET"
    assert not result["questions"]


@pytest.mark.parametrize(
    "bad",
    [
        {},
        output(work_mode="flex"),
        output(extra=True),
        output(locality="Austin"),
        output(country="ZZ"),
        "{",
    ],
)
async def test_repair(bad):
    """Verify invalid primary output triggers a correction retry on the fallback model."""
    result = await run(HiringRequest(request_text=CLEAR), bad, output(), fallback=True)
    assert result["route"] == "plan"
    assert result["intake_attempts"] == [
        dict(model=PRIMARY, outcome="invalid_output"),
        dict(model=FALLBACK, outcome="valid"),
    ]
    assert result["scope"].currency_decision.selected == "INR"


async def test_failure_and_retry_policy():
    """Verify fatal vs transient unavailability handling and retry model selection."""
    request = HiringRequest(request_text=CLEAR)
    result = await run(request, None, None)
    assert result["route"] == "stop" and result["problem"].code == "MODEL_UNAVAILABLE"
    assert [a["model"] for a in result["intake_attempts"]] == [PRIMARY, PRIMARY]
    result = await run(request, Unavailable(), fallback=True)
    assert result["route"] == "stop"
    result = await run(request, Unavailable(0), output(), fallback=True, saved="USD")
    assert result["scope"].currency_decision.origin == "memory"
    assert result["intake_attempts"][-1]["model"] == PRIMARY


async def test_native_generation(monkeypatch):
    """Verify gemini_extractor configures structured JSON output and retries on truncation."""
    payload = ExtractedScope.model_validate(output()).model_dump_json()

    def response(text):
        """Create a synthetic GenerateContentResponse with the given model text."""
        return GenerateContentResponse.model_validate(
            {
                "candidates": [
                    {
                        "finish_reason": "STOP",
                        "content": {"role": "model", "parts": [{"text": text}]},
                    }
                ]
            }
        )

    generate = AsyncMock(side_effect=[response(payload[:-1]), response(payload)])
    monkeypatch.setattr(AsyncModels, "generate_content", generate)
    graph = build_graph(
        gemini_extractor(SecretStr("offline")), markets=MARKETS, fallback_verified=True
    )
    result = await graph.ainvoke(bootstrap(HiringRequest(request_text=CLEAR), "USD"))
    assert result["route"] == "plan"
    assert generate.await_count == 2
    for call, model in zip(generate.await_args_list, [PRIMARY, FALLBACK], strict=True):
        assert call.kwargs["model"].endswith(model)
        config = call.kwargs["config"]
        assert config.response_mime_type == "application/json"
        assert "geography" in config.response_json_schema["required"]
        assert config.max_output_tokens == 2048
        assert config.http_options.retry_options.attempts == 1
        assert "USD" not in str(call.kwargs["contents"])


async def test_remote_only_and_incompatible_constraints():
    """Verify remote-only requests and incompatible constraints trigger clarification."""
    remote = await run(
        HiringRequest(request_text="Remote only"),
        output(
            role=None,
            location=None,
            locality=None,
            country=None,
            geography="missing",
            work_mode="remote",
        ),
    )
    assert remote["route"] == "clarify"
    assert [q.field for q in remote["questions"]] == ["role", "location"]
    result = await run(
        HiringRequest(request_text=CLEAR + " on-site and remote only"),
        output(incompatible=["work_mode"]),
    )
    assert [q.field for q in result["questions"]] == ["work_mode"]


async def test_country_override_rejects_stale_city():
    """Verify a country-level structured override rejects stale city locality output."""
    result = await run(
        HiringRequest(request_text=CLEAR, location="United States"),
        output(),
        output(country="US", locality=None, geography="country"),
    )
    assert result["scope"].location == "United States"
    assert result["scope"].country == "US"
    assert result["intake_attempts"][0]["outcome"] == "invalid_output"


async def test_safety_denial_is_terminal(monkeypatch):
    """Verify safety-blocked model responses terminate immediately without retrying."""
    response = GenerateContentResponse.model_validate(
        {"prompt_feedback": {"block_reason": "SAFETY"}}
    )
    generate = AsyncMock(return_value=response)
    monkeypatch.setattr(AsyncModels, "generate_content", generate)
    graph = build_graph(
        gemini_extractor(SecretStr("offline")), markets=MARKETS, fallback_verified=True
    )
    result = await graph.ainvoke(bootstrap(HiringRequest(request_text=CLEAR)))
    assert result["route"] == "stop"
    generate.assert_awaited_once()
