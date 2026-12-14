from collections.abc import Mapping
from http import HTTPStatus

import structlog
from asyncpg import InterfaceError, PostgresError
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.utils import is_body_allowed_for_status_code
from sqlalchemy import exc as database_errors
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException as StarletteHTTPException
from structlog.contextvars import get_contextvars

from app.core.config import get_settings
from app.core.middleware import UnhandledExceptionMiddleware

logger = structlog.stdlib.get_logger(__name__)


class AppError(Exception):
    """Base application exception mapped to the structured JSON error envelope."""

    status_code: int = 500
    code: str = "INTERNAL_SERVER_ERROR"

    def __init__(
        self,
        message: str,
        *,
        details: object | None = None,
        status_code: int | None = None,
        code: str | None = None,
    ) -> None:
        """Initialize an application error with message and optional status/code overrides."""
        super().__init__(message)
        self.message = message
        self.details = details

        if status_code is not None:
            self.status_code = status_code

        if code is not None:
            self.code = code


class BadRequestError(AppError):
    """HTTP 400 Bad Request application error."""

    status_code = 400
    code = "BAD_REQUEST"


class UnauthorizedError(AppError):
    """HTTP 401 Unauthorized application error."""

    status_code = 401
    code = "UNAUTHORIZED"


class ForbiddenError(AppError):
    """HTTP 403 Forbidden application error."""

    status_code = 403
    code = "FORBIDDEN"


class NotFoundError(AppError):
    """HTTP 404 Not Found application error."""

    status_code = 404
    code = "NOT_FOUND"


class ConflictError(AppError):
    """HTTP 409 Conflict application error."""

    status_code = 409
    code = "CONFLICT"


def _error_response(
    request: Request | None,
    *,
    status_code: int,
    code: str,
    message: str,
    details: object | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """Build a JSONResponse matching the shared API error envelope."""
    request_id = (
        get_contextvars().get("request_id")
        if request is None
        else getattr(request.state, "request_id", None)
    )

    return JSONResponse(
        status_code=status_code,
        headers=headers,
        content={
            "error": {
                "code": code,
                "message": message,
                "details": jsonable_encoder(details),
                "request_id": request_id,
            }
        },
    )


class ErrorEnvelopeCORSMiddleware(CORSMiddleware):
    """CORS middleware emitting rejected preflight responses in the shared error envelope."""

    def preflight_response(self, request_headers: Headers) -> Response:
        """Wrap CORS preflight failures in the standard JSON error envelope."""
        response = super().preflight_response(request_headers)
        if response.status_code < 400:
            return response

        headers = {
            key: value
            for key, value in response.headers.items()
            if key not in {"content-type", "content-length"}
        }

        return _error_response(
            None,
            status_code=response.status_code,
            code="CORS_PREFLIGHT_REJECTED",
            message=bytes(response.body).decode("utf-8"),
            headers=headers,
        )


async def _app_error(request: Request, exc: AppError) -> JSONResponse:
    """Render an AppError instance as a structured JSON error response."""
    if exc.status_code >= 500:
        logger.error(
            "Application error response",
            code=exc.code,
            status_code=exc.status_code,
            path=request.scope["path"],
        )

    return _error_response(
        request,
        status_code=exc.status_code,
        code=exc.code,
        message=exc.message,
        details=exc.details,
        headers={"Retry-After": "5"} if exc.status_code == 429 else None,
    )


async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Format FastAPI/Pydantic validation errors into a 422 VALIDATION_ERROR envelope."""
    details = [
        {
            "field": ".".join(map(str, error["loc"])),
            "message": error["msg"],
            "type": error["type"],
        }
        for error in exc.errors()
    ]

    return _error_response(
        request,
        status_code=422,
        code="VALIDATION_ERROR",
        message="Request validation failed",
        details=details,
    )


async def _http_error(request: Request, exc: StarletteHTTPException) -> Response:
    """Render Starlette HTTPException responses in the shared error envelope when allowed."""
    if not is_body_allowed_for_status_code(exc.status_code):
        return Response(status_code=exc.status_code, headers=exc.headers)

    try:
        status = HTTPStatus(exc.status_code)
        code, message = status.name, status.phrase
    except ValueError:
        code, message = f"HTTP_{exc.status_code}", "HTTP error"

    details = None
    if isinstance(exc.detail, str):
        message = exc.detail
    else:
        details = exc.detail

    return _error_response(
        request,
        status_code=exc.status_code,
        code=code,
        message=message,
        details=details,
        headers=exc.headers,
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Register structured error handlers and unhandled-exception middleware on the app."""
    settings = get_settings()
    expose_exception_details = settings.APP_ENV == "local" and settings.DEBUG

    @app.exception_handler(Exception)
    async def unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
        """Log and mask unexpected server exceptions unless local debug mode is enabled."""
        # Uvicorn logs a failure propagated after the response has already started.
        if not getattr(request.state, "_response_started", False):
            logger.exception(
                "Unhandled HTTP request exception",
                method=request.method,
                path=request.scope["path"],
            )

        return _error_response(
            request,
            status_code=500,
            code="INTERNAL_SERVER_ERROR",
            message=(str(exc) if expose_exception_details else "") or "Internal server error",
        )

    async def unavailable(request: Request, exc: Exception) -> JSONResponse:
        """Return a 503 DATABASE_UNAVAILABLE envelope for transient database errors."""
        logger.error(
            "Database unavailable during HTTP request",
            method=request.method,
            path=request.scope["path"],
            error_type=type(exc).__name__,
        )
        return _error_response(
            request,
            status_code=503,
            code="DATABASE_UNAVAILABLE",
            message="Database unavailable. Retry with the same key.",
        )

    for error in (
        InterfaceError,
        PostgresError,
        database_errors.OperationalError,
        database_errors.InterfaceError,
        database_errors.DisconnectionError,
        database_errors.TimeoutError,
        OSError,
    ):
        app.add_exception_handler(error, unavailable)

    app.exception_handler(AppError)(_app_error)
    app.exception_handler(RequestValidationError)(_validation_error)
    app.exception_handler(StarletteHTTPException)(_http_error)
    # Starlette installs its server error handler outside user middleware and re-raises.
    # Handle route failures inside the request middleware before a response starts.
    app.add_middleware(UnhandledExceptionMiddleware, handler=unhandled_exception)
