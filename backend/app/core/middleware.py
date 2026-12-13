import re
from collections.abc import Awaitable, Callable
from time import perf_counter
from uuid import uuid4

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from structlog.contextvars import bind_contextvars, clear_contextvars

logger = structlog.stdlib.get_logger(__name__)
REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,128}")


class RequestContextMiddleware:
    """Pure ASGI middleware binding a validated X-Request-ID and logging request metrics."""

    def __init__(self, app: ASGIApp) -> None:
        """Store the wrapped ASGI application."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Propagate request_id through structlog contextvars and response headers."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = Headers(scope=scope).get("X-Request-ID")
        if request_id is None or REQUEST_ID_PATTERN.fullmatch(request_id) is None:
            request_id = str(uuid4())

        scope.setdefault("state", {})["request_id"] = request_id
        clear_contextvars()
        bind_contextvars(request_id=request_id)
        started_at = perf_counter()
        status_code: int | None = None

        async def send_with_request_id(message: Message) -> None:
            """Inject X-Request-ID and capture the HTTP status code on response start."""
            nonlocal status_code

            if message["type"] == "http.response.start":
                status_code = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request_id

            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            try:
                logger.info(
                    "request_complete",
                    method=scope["method"],
                    path=scope["path"],
                    status_code=status_code,
                    duration_ms=round((perf_counter() - started_at) * 1000, 2),
                )
            finally:
                clear_contextvars()


class SecurityHeadersMiddleware:
    """Pure ASGI middleware adding defensive HTTP security and cache headers."""

    def __init__(self, app: ASGIApp) -> None:
        """Store the wrapped ASGI application."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Attach standard security headers to outgoing HTTP responses."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_security_headers(message: Message) -> None:
            """Set nosniff, frame, referrer, and API cache-control headers on response start."""
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                if scope["path"].startswith("/api/"):
                    headers["Cache-Control"] = "no-store"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "strict-origin-when-cross-origin"

            await send(message)

        await self.app(scope, receive, send_with_security_headers)


class UnhandledExceptionMiddleware:
    """Pure ASGI middleware catching route exceptions before response headers are sent."""

    def __init__(
        self,
        app: ASGIApp,
        handler: Callable[[Request, Exception], Awaitable[Response]],
    ) -> None:
        """Store the wrapped ASGI app and async exception response handler."""
        self.app = app
        self.handler = handler

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Invoke the fallback error handler if an exception occurs before response start."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        state = scope.setdefault("state", {})

        async def track_response_start(message: Message) -> None:
            """Mark response_started once HTTP headers begin streaming."""
            if message["type"] == "http.response.start":
                state["_response_started"] = True

            await send(message)

        try:
            await self.app(scope, receive, track_response_start)
        except Exception as exc:
            if state.get("_response_started"):
                raise

            response = await self.handler(Request(scope, receive=receive), exc)
            await response(scope, receive, send)
