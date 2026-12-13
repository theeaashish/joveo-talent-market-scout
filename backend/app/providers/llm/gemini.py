import asyncio
from collections.abc import Awaitable, Callable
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
from pydantic import SecretStr

from app.agent.prompts.intake import IntakeContext, messages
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
    code = getattr(cause, "code", None)

    if not isinstance(
        error,
        (
            ModelConnectionError,
            ModelRateLimitError,
            ModelTimeoutError,
            httpx.TransportError,
            TimeoutError,
        ),
    ) and not (isinstance(code, int) and 500 <= code < 600):
        return None

    headers = getattr(getattr(cause, "response", None), "headers", {})
    value = headers.get("Retry-After")
    if not value:
        return 1

    try:
        if value.isdigit():
            return float(value)
        return max(0, (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return None


def gemini_extractor(api_key: SecretStr) -> Extractor:
    """Create an async Gemini extractor function bound to the given API key."""
    clients = {}

    async def extract(context: IntakeContext, model: str, correction: bool) -> object:
        """Invoke the Gemini model to extract a structured hiring scope JSON payload."""
        if model not in clients:
            chat = ChatGoogleGenerativeAI(
                model=model,
                api_key=api_key,
                vertexai=False,
                use_interactions_api=False,
                retries=1,
                request_timeout=35,
                max_tokens=2048,
            )
            clients[model] = chat.with_structured_output(
                ExtractedScope, method="json_schema", include_raw=True
            )

        try:
            async with asyncio.timeout(35):
                result = await clients[model].ainvoke(messages(context, correction))
        except (ModelError, ChatGoogleGenerativeAIError, httpx.HTTPError, TimeoutError) as exc:
            raise Unavailable(retry_delay(exc)) from None

        raw = result["raw"]
        finish = raw.response_metadata.get("finish_reason")
        feedback = raw.response_metadata.get("prompt_feedback") or {}

        if feedback.get("block_reason") or finish not in ("STOP", "MAX_TOKENS", None):
            raise Unavailable()

        if finish == "MAX_TOKENS" or result["parsing_error"]:
            return None

        # LangChain's partial JSON parser can repair a truncated response.
        return ExtractedScope.model_validate_json(raw.text)

    return extract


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

        finish = raw.response_metadata.get("finish_reason")
        feedback = raw.response_metadata.get("prompt_feedback") or {}

        if feedback.get("block_reason"):
            raise Unavailable()

        if finish in ("MAX_TOKENS", "MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL"):
            raise ValueError("Invalid tool call")

        if finish not in ("STOP", None):
            raise Unavailable()

        return raw

    return select
