import logging
import sys

import structlog
from structlog.contextvars import get_contextvars, merge_contextvars
from structlog.typing import Processor

from app.core.config import Settings


class _AccessLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # RequestContextMiddleware emits the access record for these requests.
        return record.name != "uvicorn.access" or "request_id" not in get_contextvars()


def configure_logging(settings: Settings) -> None:
    common_processors: list[Processor] = [
        merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
    ]
    rendering_processors: list[Processor] = [
        structlog.stdlib.ProcessorFormatter.remove_processors_meta
    ]
    if settings.APP_ENV == "local":
        rendering_processors.append(structlog.dev.ConsoleRenderer(colors=sys.stdout.isatty()))
    else:
        rendering_processors.extend(
            [structlog.processors.format_exc_info, structlog.processors.JSONRenderer()]
        )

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

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=common_processors,
            processors=rendering_processors,
        )
    )
    handler.addFilter(_AccessLogFilter())
    logging.basicConfig(level=settings.LOG_LEVEL.upper(), handlers=[handler], force=True)

    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.setLevel(logging.NOTSET)
        logger.propagate = True
