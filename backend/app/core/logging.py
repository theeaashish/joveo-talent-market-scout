import logging
import os
import re
import sys
from copy import copy
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy.engine import make_url
from structlog.contextvars import get_contextvars, merge_contextvars
from structlog.typing import EventDict, Processor, WrappedLogger

from app.core.config import Settings

ANSI_RESET = "\x1b[0m"
ANSI_DIM = "\x1b[2m"
ANSI_GRAY = "\x1b[90m"
ANSI_BLUE = "\x1b[34m"
ANSI_YELLOW = "\x1b[33m"
ANSI_RED = "\x1b[31m"
ANSI_BOLD_RED = "\x1b[1;31m"
ANSI_GREEN = "\x1b[32m"
ANSI_CYAN = "\x1b[36m"

LEVEL_COLORS: dict[str, str] = {
    "DEBUG": ANSI_GRAY,
    "INFO": ANSI_BLUE,
    "WARNING": ANSI_YELLOW,
    "ERROR": ANSI_RED,
    "CRITICAL": ANSI_BOLD_RED,
}

SUCCESS_OUTCOMES = frozenset({"valid", "success", "completed"})
HEALTHCHECK_PATHS = frozenset({"/health/live", "/health/ready"})


def http_status_color(status_code: int | None) -> str | None:
    """Return the ANSI color sequence for an HTTP status code class, if applicable."""
    if status_code is None:
        return None
    if 200 <= status_code < 300:
        return ANSI_GREEN
    if 300 <= status_code < 400:
        return ANSI_CYAN
    if 400 <= status_code < 500:
        return ANSI_YELLOW
    if 500 <= status_code < 600:
        return ANSI_RED
    return None


def resolve_message_color(
    level: str,
    *,
    status_code: int | None = None,
    outcome: object = None,
    success: object = None,
) -> str:
    """Choose the display ANSI color for a log message without altering its severity level."""
    if (status_color := http_status_color(status_code)) is not None:
        return status_color

    normalized_level = level.upper()
    if normalized_level == "INFO" and (
        success is True
        or (isinstance(success, str) and success.lower() == "true")
        or (isinstance(outcome, str) and outcome.lower() in SUCCESS_OUTCOMES)
    ):
        return ANSI_GREEN

    return LEVEL_COLORS.get(normalized_level, "")


def format_display_timestamp(raw_timestamp: object, timezone: ZoneInfo) -> str:
    """Format a UTC ISO timestamp into DD MMM YYYY, HH:mm:ss.SSS TZ for human-readable logs."""
    if isinstance(raw_timestamp, str):
        try:
            parsed = datetime.fromisoformat(raw_timestamp)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
        except ValueError:
            parsed = datetime.now(UTC)
    else:
        parsed = datetime.now(UTC)

    localized = parsed.astimezone(timezone)
    tz_name = localized.tzname() or timezone.key
    return f"{localized:%d %b %Y, %H:%M:%S}.{localized.microsecond // 1000:03d} {tz_name}"


def _format_context_value(value: Any) -> str:
    """Format a structured context value as a single-line human-readable token."""
    if isinstance(value, str):
        if not value or any(ch in value for ch in (" ", "\t", "=", "|", '"', "'", "\r", "\n")):
            return repr(value)
        return value
    return repr(value)


def _format_correlation_id(event_dict: EventDict) -> str:
    """Extract a clearly distinguished request ID, run ID, or SYSTEM correlation marker."""
    request_id = event_dict.pop("request_id", None)
    if isinstance(request_id, str) and request_id:
        return f"req:{request_id}"

    run_id = event_dict.pop("run_id", None)
    if run_id is not None and str(run_id):
        return f"run:{run_id}"

    return "SYSTEM"


class HumanReadableRenderer:
    """Render logs as `REQUEST_ID | TIMESTAMP | LEVEL | FILE:FUNCTION:LINE | MESSAGE | CONTEXT`."""

    def __init__(self, *, timezone: ZoneInfo, colors: bool = False) -> None:
        self.timezone = timezone
        self.colors = colors

    def __call__(self, _: WrappedLogger, __: str, event_dict: EventDict) -> str:
        correlation_id = _format_correlation_id(event_dict)
        timestamp = format_display_timestamp(event_dict.pop("timestamp", None), self.timezone)
        level = str(event_dict.pop("level", "info")).upper()

        filename = str(event_dict.pop("filename", None) or "?")
        func_name = str(event_dict.pop("func_name", None) or "?")
        lineno = event_dict.pop("lineno", None)
        callsite = f"{filename}:{func_name}:{lineno if lineno is not None else '?'}"

        raw_message = str(event_dict.pop("event", ""))
        message = " ".join(raw_message.splitlines()).replace(" | ", " / ")

        stack = event_dict.pop("stack", None)
        exception = event_dict.pop("exception", None)

        logger_name = event_dict.get("logger")
        if isinstance(logger_name, str) and logger_name.startswith("app."):
            event_dict.pop("logger", None)

        raw_status = event_dict.get("status_code")
        status_code = (
            raw_status if isinstance(raw_status, int) and not isinstance(raw_status, bool) else None
        )
        outcome = event_dict.get("outcome")
        success = event_dict.get("success")

        context_parts: list[str] = []
        for key in sorted(event_dict):
            rendered = f"{key}={_format_context_value(event_dict[key])}"
            if self.colors and key == "status_code":
                status_color = http_status_color(status_code)
                if status_color:
                    rendered = f"{status_color}{rendered}{ANSI_RESET}"
            context_parts.append(rendered)

        if self.colors:
            level_color = LEVEL_COLORS.get(level, "")
            message_color = resolve_message_color(
                level, status_code=status_code, outcome=outcome, success=success
            )
            level_text = f"{level_color}{level}{ANSI_RESET}" if level_color else level
            message_text = f"{message_color}{message}{ANSI_RESET}" if message_color else message
            timestamp_text = f"{ANSI_DIM}{timestamp}{ANSI_RESET}"
            callsite_text = f"{ANSI_DIM}{callsite}{ANSI_RESET}"
            correlation_text = (
                f"{ANSI_DIM}{correlation_id}{ANSI_RESET}"
                if correlation_id == "SYSTEM"
                else correlation_id
            )
        else:
            correlation_text = correlation_id
            timestamp_text = timestamp
            level_text = level
            callsite_text = callsite
            message_text = message

        fields = [correlation_text, timestamp_text, level_text, callsite_text, message_text]
        if context_parts:
            fields.append(" ".join(context_parts))

        line = " | ".join(fields)
        if stack is not None:
            line += f"\n{stack}"
            if exception is not None:
                line += f"\n\n{'=' * 79}\n"
        if exception is not None:
            line += f"\n{exception}"

        return line


class _AccessLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # RequestContextMiddleware emits the access record for these requests.
        return record.name != "uvicorn.access" or "request_id" not in get_contextvars()


def _keep_non_noisy_record(record: logging.LogRecord) -> bool:
    """Suppress INFO-level 2xx healthcheck access noise while keeping warnings and failures."""
    if record.levelno != logging.INFO:
        return True

    event = record.msg
    if isinstance(event, dict) and event.get("event") in (
        "request_complete",
        "Health check completed",
        "HTTP request completed",
    ):
        path, status = event.get("path"), event.get("status_code")
    elif (
        record.name == "uvicorn.access" and isinstance(record.args, tuple) and len(record.args) == 5
    ):
        _, _, path, _, status = record.args
        path = str(path).partition("?")[0]
    else:
        return True

    return not (path in HEALTHCHECK_PATHS and isinstance(status, int) and 200 <= status < 300)


# HTTP clients log full URLs and headers; LLM/LangChain/LangSmith warnings can echo payloads.
_CLIENT_LOGGERS = (
    "httpx",
    "httpx2",
    "httpcore",
    "httpcore2",
    "aiohttp",
    "urllib3",
    "requests",
    "google.auth",
    "google.api_core",
    "google.genai",
    "google.generativeai",
    "google_genai",
    "langchain_google_genai",
    "langchain",
    "langchain_core",
    "langchain_protocol",
    "langgraph_sdk",
    "langsmith",
)


def _safe_client_record(record: logging.LogRecord) -> bool | logging.LogRecord:
    """Drop INFO/DEBUG external client chatter and redact bodies/tracebacks on WARNING+."""
    if not any(
        record.name == name or record.name.startswith(name + ".") for name in _CLIENT_LOGGERS
    ):
        return True
    if record.levelno < logging.WARNING:
        return False

    # Python 3.12 handler filters can replace a record without affecting other handlers.
    safe = copy(record)
    safe.msg = "External client diagnostic redacted"
    if record.exc_info and record.exc_info[0]:
        safe.msg += f" ({record.exc_info[0].__name__})"
    if hasattr(record, "_logger"):
        safe.msg = {"event": safe.msg}
    safe.args = ()
    safe.exc_info = safe.exc_text = safe.stack_info = None
    return safe


_SENSITIVE_FIELDS = {
    "prompt",
    "raw_prompt",
    "messages",
    "provider_response",
    "raw_response",
    "api_key",
    "app_key",
    "x_goog_api_key",
    "x_api_key",
    "authorization",
    "token",
    "access_token",
    "bearer_token",
    "password",
    "db_password",
    "database_password",
    "username",
    "db_user",
    "database_user",
    "database_url",
    "test_database_url",
}


def _redactor(settings: Settings) -> Processor:
    """Build a processor that recursively redacts credentials, tokens, and sensitive keys."""
    secrets = [
        settings.GEMINI_API_KEY,
        settings.ADZUNA_APP_KEY,
        settings.ADZUNA_APP_ID,
        settings.CURSOR_SIGNING_KEY,
        *settings.API_TOKENS.values(),
    ]
    values = {s.get_secret_value() for s in secrets if s}
    for url in (settings.DATABASE_URL, settings.TEST_DATABASE_URL):
        if not url:
            continue
        database = make_url(url)
        for password in (database.password, database.query.get("password")):
            if isinstance(password, str) and password:
                values.update((password, quote(password, safe="")))

    patterns = [
        r"(?i:bearer)\s+[^\s,'\"]+",
        r"(?i:postgres(?:ql)?(?:\+\w+)?://)\S+",
        r"""(?i:\b(?:user|password)\s*=\s*)(?:'[^']*'|"[^"]*"|\S+)""",
        *(re.escape(value) for value in sorted(values, key=len, reverse=True)),
    ]
    sensitive = re.compile("|".join(patterns))

    def clean(value: Any, key: object = None) -> Any:
        if isinstance(key, str) and key.lower().replace("-", "_") in _SENSITIVE_FIELDS:
            return "[redacted]"
        if isinstance(value, str):
            return sensitive.sub("[redacted]", value)
        if isinstance(value, dict):
            return {k: clean(item, k) for k, item in value.items()}
        if isinstance(value, list):
            return [clean(item) for item in value]
        if isinstance(value, tuple):
            return tuple(clean(item) for item in value)
        return value

    def redact(_: WrappedLogger, __: str, event: EventDict) -> EventDict:
        return clean(event)

    return redact


def _terminal_colors_enabled() -> bool:
    """Enable ANSI colors for interactive terminals unless NO_COLOR is set."""
    return sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def configure_logging(settings: Settings) -> None:
    """Configure Structlog and stdlib logging with JSON stdout, readable files, and redaction."""
    display_tz = ZoneInfo(settings.LOG_TIMEZONE)
    common_processors: list[Processor] = [
        merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.CallsiteParameterAdder(
            {
                structlog.processors.CallsiteParameter.FILENAME,
                structlog.processors.CallsiteParameter.FUNC_NAME,
                structlog.processors.CallsiteParameter.LINENO,
            }
        ),
    ]
    redact = _redactor(settings)

    def formatter(renderer: Processor) -> structlog.stdlib.ProcessorFormatter:
        return structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=common_processors,
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.processors.format_exc_info,
                redact,
                renderer,
            ],
        )

    stdout = logging.StreamHandler(sys.stdout)
    stdout.setFormatter(
        formatter(
            HumanReadableRenderer(timezone=display_tz, colors=_terminal_colors_enabled())
            if settings.APP_ENV == "local"
            else structlog.processors.JSONRenderer()
        )
    )
    handlers: list[logging.Handler] = [stdout]

    if settings.LOG_FILE and settings.LOG_FILE.strip():
        path = Path(settings.LOG_FILE.strip())
        path.parent.mkdir(parents=True, exist_ok=True)
        file = RotatingFileHandler(path, maxBytes=10 * 1024**2, backupCount=3, encoding="utf-8")
        file.setFormatter(formatter(HumanReadableRenderer(timezone=display_tz, colors=False)))
        handlers.append(file)

    for handler in handlers:
        handler.addFilter(_AccessLogFilter())
        handler.addFilter(_keep_non_noisy_record)
        handler.addFilter(_safe_client_record)

    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            *common_processors,
            structlog.stdlib.PositionalArgumentsFormatter(),
            structlog.processors.StackInfoRenderer(),
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=False,
    )

    logging.basicConfig(level=settings.LOG_LEVEL.upper(), handlers=handlers, force=True)

    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.setLevel(logging.NOTSET)
        logger.propagate = True
