import json
import re
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from contextvars import ContextVar
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx
import structlog
from langchain_core.exceptions import (
    ModelConnectionError,
    ModelError,
    ModelRateLimitError,
    ModelTimeoutError,
)
from langchain_core.messages import AIMessage
from langchain_core.tools import BaseTool
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_google_genai.chat_models import ChatGoogleGenerativeAIError
from pydantic import BaseModel, SecretStr, ValidationError

from app.agent.prompts.intake import IntakeContext, messages
from app.agent.schemas.analysis import BatchExtraction, BriefDraft
from app.agent.schemas.intake import ExtractedScope

logger = structlog.get_logger(__name__)

PRIMARY = "gemini-3.5-flash-lite"
FALLBACK = "gemini-3.1-flash-lite"
Extractor = Callable[[IntakeContext, str, bool], Awaitable[object]]


class Unavailable(Exception):
    """Only transient errors carry a safe retry delay."""

    def __init__(self, delay: float | None = None):
        """Initialize the error with an optional retry delay in seconds."""
        self.delay = delay


class SchemaRejected(Unavailable):
    """The same response format cannot be used for another batch."""


class QuotaExceeded(Unavailable):
    """A daily refusal or a rate limit that may clear after one backoff."""


def provider_failure(error: Exception) -> Unavailable:
    """Classify a provider exception as QuotaExceeded (429/daily) or Unavailable."""
    cause = error.__cause__ or error
    code = getattr(cause, "code", None) or getattr(
        getattr(cause, "response", None), "status_code", None
    )

    if code == 400:
        # Never log provider bodies: they can echo prompts or private job data.
        if "too many states" in str(cause).lower() and "schema" in str(cause).lower():
            logger.warning("Gemini request rejected", status=400, reason="schema_complexity")
            return SchemaRejected()
        logger.warning("Gemini request rejected", status=400, reason="invalid_request")

    if code != 429 and not isinstance(error, ModelRateLimitError):
        delay = retry_delay(error)
        logger.warning(
            "Gemini provider request failed",
            status=code,
            error_type=type(cause).__name__,
            retryable=delay is not None,
            delay_seconds=delay,
        )
        return Unavailable(delay)

    # Daily and zero-allocation limits do not clear with a short RetryInfo wait.
    details = str(getattr(cause, "details", "")) + " " + str(cause)
    if re.search(r"per[ _-]?day|daily|limit[\s'\":=]+0\b", details, re.I):
        logger.warning("Gemini daily quota exhausted", status=code)
        return QuotaExceeded()

    delay = retry_delay(error)
    logger.warning("Gemini rate limit encountered", status=code, delay_seconds=delay)
    return QuotaExceeded(delay)


def retry_delay(error: Exception) -> float | None:
    """Return a retry delay in seconds for transient errors, or None if fatal."""
    cause = error.__cause__ or error
    response = getattr(cause, "response", None)
    code = getattr(cause, "code", None) or getattr(response, "status_code", None)

    if not isinstance(
        error,
        (
            ModelConnectionError,
            ModelRateLimitError,
            ModelTimeoutError,
            httpx.TransportError,
            TimeoutError,
        ),
    ) and not (isinstance(code, int) and (code == 429 or 500 <= code < 600)):
        return None

    headers = getattr(response, "headers", {})
    value = headers.get("Retry-After")
    delays = []

    if value:
        try:
            if value.isdigit():
                delays.append(float(value))
            else:
                delays.append((parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return None

    # Google may supply a protobuf RetryInfo duration instead of an HTTP header.
    payload = getattr(cause, "details", None)
    if isinstance(payload, dict):
        body = payload.get("error", payload)
        details = body.get("details") if isinstance(body, dict) else None

        if isinstance(details, list):
            for detail in details:
                if isinstance(detail, dict) and "retryDelay" in detail:
                    duration = str(detail["retryDelay"])
                    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?s", duration):
                        return None
                    delays.append(float(duration[:-1]))

    return max(0, max(delays, default=1))


Prompt = list[tuple[str, str]]
Generation = Callable[[Prompt, str], Awaitable[object]]
usage_metadata: ContextVar[dict[str, int] | None] = ContextVar("usage", default=None)


def check_response(raw: AIMessage) -> None:
    """Record token usage metadata and raise Unavailable or ValueError on bad finish states."""
    usage = usage_metadata.get()
    if usage is not None and raw.usage_metadata:
        usage.update(
            input_tokens=raw.usage_metadata["input_tokens"],
            output_tokens=raw.usage_metadata["output_tokens"],
        )
        reasoning = raw.usage_metadata.get("output_token_details", {}).get("reasoning")

        if reasoning is not None:
            usage["thinking_tokens"] = reasoning

    finish = raw.response_metadata.get("finish_reason")
    feedback = raw.response_metadata.get("prompt_feedback") or {}

    if feedback.get("block_reason"):
        logger.warning(
            "Gemini response blocked by safety filter", block_reason=feedback.get("block_reason")
        )
        raise Unavailable()

    if finish in ("MAX_TOKENS", "MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL"):
        logger.warning("Gemini generation incomplete", finish_reason=finish)
        raise ValueError("Incomplete generation")

    if finish not in ("STOP", None):
        logger.warning("Gemini generation stopped unexpectedly", finish_reason=finish)
        raise Unavailable()


def response_schema(schema: type[BaseModel]) -> type[BaseModel] | dict:
    """Keep the batch size constraint local to avoid Gemini's grammar state limit."""
    if schema is not BatchExtraction:
        return schema

    wire = schema.model_json_schema()
    wire["properties"]["rows"].pop("maxItems", None)
    return wire


def structured(
    api_key: SecretStr,
    schema: type[BaseModel],
    max_tokens: int,
    stack: AsyncExitStack | None = None,
) -> Generation:
    """Create a structured-output Gemini generation callable bound to a Pydantic schema."""
    clients = {}

    async def generate(prompt: Prompt, model: str) -> object:
        """Invoke the Gemini model and parse raw JSON against the bound schema."""
        if model not in clients:
            chat = ChatGoogleGenerativeAI(
                model=model,
                api_key=api_key,
                vertexai=False,
                use_interactions_api=False,
                retries=1,
                request_timeout=35,
                max_tokens=max_tokens,
            )
            if stack:
                stack.push_async_callback(chat.aclose)
            clients[model] = chat.with_structured_output(
                response_schema(schema), method="json_schema", include_raw=True
            )

        try:
            result = await clients[model].ainvoke(prompt)
        except (ModelError, ChatGoogleGenerativeAIError, httpx.HTTPError, TimeoutError) as exc:
            raise provider_failure(exc) from None

        raw = result["raw"]
        check_response(raw)

        # Reject LangChain's partial JSON repairs. A complete but malformed array
        # can still be assessed row by row after the one correction attempt.
        payload = json.loads(raw.text)
        try:
            return schema.model_validate(payload)
        except ValidationError:
            # The batch validator can salvage individually grounded rows.
            return payload

    return generate


def gemini_extractor(api_key: SecretStr, stack: AsyncExitStack | None = None) -> Extractor:
    """Create an async Gemini extractor function bound to ExtractedScope."""
    generate = structured(api_key, ExtractedScope, 2048, stack)

    async def extract(context: IntakeContext, model: str, correction: bool) -> object:
        """Invoke the Gemini model to extract a structured hiring scope JSON payload."""
        return await generate(messages(context, correction), model)

    return extract


def gemini_analysis(api_key: SecretStr, stack: AsyncExitStack | None = None) -> Generation:
    """Create a Gemini generation function bound to BatchExtraction."""
    return structured(api_key, BatchExtraction, 8192, stack)


def gemini_composer(api_key: SecretStr, stack: AsyncExitStack | None = None) -> Generation:
    """Create a Gemini generation function bound to BriefDraft."""
    return structured(api_key, BriefDraft, 1024, stack)


Selector = Callable[[BaseTool, list[tuple[str, str]], str], Awaitable[AIMessage]]


def gemini_selector(api_key: SecretStr, stack: AsyncExitStack | None = None) -> Selector:
    """Use a separate native tool-calling turn without structured output or chat history."""
    clients: dict[str, ChatGoogleGenerativeAI] = {}

    async def select(tool: BaseTool, prompt: list[tuple[str, str]], model: str) -> AIMessage:
        """Invoke the Gemini model with the search tool bound and validate its response."""
        if model not in clients:
            clients[model] = ChatGoogleGenerativeAI(
                model=model,
                api_key=api_key,
                vertexai=False,
                use_interactions_api=False,
                retries=1,
                request_timeout=35,
                max_tokens=1024,
            )
            if stack:
                stack.push_async_callback(clients[model].aclose)

        try:
            raw = await clients[model].bind_tools([tool]).ainvoke(prompt)
        except (ModelError, ChatGoogleGenerativeAIError, httpx.HTTPError, TimeoutError) as exc:
            raise provider_failure(exc) from None

        if not isinstance(raw, AIMessage):
            raise ValueError("Missing model message")

        check_response(raw)
        return raw

    return select
