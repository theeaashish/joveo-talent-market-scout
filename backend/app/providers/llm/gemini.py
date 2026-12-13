import json
import re
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx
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
from pydantic import BaseModel, SecretStr

from app.agent.prompts.intake import IntakeContext, messages
from app.agent.schemas.analysis import BatchExtraction, BriefDraft
from app.agent.schemas.intake import ExtractedScope

PRIMARY = "gemini-3.5-flash-lite"
FALLBACK = "gemini-3.1-flash-lite"
Extractor = Callable[[IntakeContext, str, bool], Awaitable[object]]


class Unavailable(Exception):
    """Only transient errors carry a safe retry delay."""

    def __init__(self, delay: float | None = None):
        """Initialize the error with an optional retry delay in seconds."""
        self.delay = delay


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
        raise Unavailable()

    if finish in ("MAX_TOKENS", "MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL"):
        raise ValueError("Incomplete generation")

    if finish not in ("STOP", None):
        raise Unavailable()


def structured(api_key: SecretStr, schema: type[BaseModel], max_tokens: int) -> Generation:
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
            clients[model] = chat.with_structured_output(
                schema, method="json_schema", include_raw=True
            )

        try:
            result = await clients[model].ainvoke(prompt)
        except (ModelError, ChatGoogleGenerativeAIError, httpx.HTTPError, TimeoutError) as exc:
            raise Unavailable(retry_delay(exc)) from None

        raw = result["raw"]
        check_response(raw)

        # Reject LangChain's partial JSON repairs. A complete but malformed array
        # can still be assessed row by row after the one correction attempt.
        payload = json.loads(raw.text)
        if result["parsing_error"]:
            return payload

        return schema.model_validate(payload)

    return generate


def gemini_extractor(api_key: SecretStr) -> Extractor:
    """Create an async Gemini extractor function bound to ExtractedScope."""
    generate = structured(api_key, ExtractedScope, 2048)

    async def extract(context: IntakeContext, model: str, correction: bool) -> object:
        """Invoke the Gemini model to extract a structured hiring scope JSON payload."""
        return await generate(messages(context, correction), model)

    return extract


def gemini_analysis(api_key: SecretStr) -> Generation:
    """Create a Gemini generation function bound to BatchExtraction."""
    return structured(api_key, BatchExtraction, 8192)


def gemini_composer(api_key: SecretStr) -> Generation:
    """Create a Gemini generation function bound to BriefDraft."""
    return structured(api_key, BriefDraft, 1024)


Selector = Callable[[BaseTool, list[tuple[str, str]], str], Awaitable[AIMessage]]


def gemini_selector(api_key: SecretStr) -> Selector:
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

        try:
            raw = await clients[model].bind_tools([tool]).ainvoke(prompt)
        except (ModelError, ChatGoogleGenerativeAIError, httpx.HTTPError, TimeoutError) as exc:
            raise Unavailable(retry_delay(exc)) from None

        if not isinstance(raw, AIMessage):
            raise ValueError("Missing model message")

        check_response(raw)
        return raw

    return select
