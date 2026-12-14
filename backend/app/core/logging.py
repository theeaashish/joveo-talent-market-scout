import logging
import re
import sys
from copy import copy
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any
from urllib.parse import quote

import structlog
from sqlalchemy.engine import make_url
from structlog.contextvars import get_contextvars, merge_contextvars
from structlog.typing import EventDict, Processor

from app.core.config import Settings


class _AccessLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # RequestContextMiddleware emits the access record for these requests.
        return record.name != "uvicorn.access" or "request_id" not in get_contextvars()


def _keep_file_record(record: logging.LogRecord) -> bool:
    if record.levelno >= logging.WARNING:
        return True

    event = record.msg
    if isinstance(event, dict) and event.get("event") == "request_complete":
        path, status = event.get("path"), event.get("status_code")
    elif (
        record.name == "uvicorn.access" and isinstance(record.args, tuple) and len(record.args) == 5
    ):
        _, _, path, _, status = record.args
        path = str(path).partition("?")[0]
    else:
        return True

    return not (
        path in ("/health/live", "/health/ready")
        and isinstance(status, int)
        and 200 <= status < 300
    )


# HTTP clients log full URLs and headers. Gemini warnings can include message content.
_CLIENT_LOGGERS = (
    "httpx",
    "httpcore",
    "aiohttp",
    "urllib3",
    "google.auth",
    "google.api_core",
    "google.genai",
    "google.generativeai",
    "google_genai",
    "langchain_google_genai",
    "langchain",
    "langchain_core",
)


def _safe_client_record(record: logging.LogRecord) -> bool | logging.LogRecord:
    if not any(
        record.name == name or record.name.startswith(name + ".") for name in _CLIENT_LOGGERS
    ):
        return True
    if record.levelno < logging.WARNING:
        return False

    # Python 3.12 handler filters can replace a record without affecting other handlers.
    safe = copy(record)
    safe.msg = "client_diagnostic_redacted"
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

    def redact(_, __, event: EventDict) -> EventDict:
        return clean(event)

    return redact


def configure_logging(settings: Settings) -> None:
    common_processors: list[Processor] = [
        merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
    ]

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

    redact = _redactor(settings)
    stdout = logging.StreamHandler(sys.stdout)
    stdout.setFormatter(
        formatter(
            structlog.dev.ConsoleRenderer(
                colors=sys.stdout.isatty(), exception_formatter=structlog.dev.plain_traceback
            )
            if settings.APP_ENV == "local"
            else structlog.processors.JSONRenderer()
        )
    )
    handlers: list[logging.Handler] = [stdout]
    if settings.LOG_FILE and settings.LOG_FILE.strip():
        path = Path(settings.LOG_FILE.strip())
        path.parent.mkdir(parents=True, exist_ok=True)
        file = RotatingFileHandler(path, maxBytes=10 * 1024**2, backupCount=3, encoding="utf-8")
        file.setFormatter(
            formatter(
                structlog.dev.ConsoleRenderer(
                    colors=False, exception_formatter=structlog.dev.plain_traceback
                )
            )
        )
        file.addFilter(_keep_file_record)
        handlers.append(file)

    for handler in handlers:
        handler.addFilter(_AccessLogFilter())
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
        cache_logger_on_first_use=True,
    )

    logging.basicConfig(level=settings.LOG_LEVEL.upper(), handlers=handlers, force=True)

    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.setLevel(logging.NOTSET)
        logger.propagate = True
