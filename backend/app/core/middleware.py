import re
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from time import monotonic, perf_counter
from uuid import uuid4

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from structlog.contextvars import bind_contextvars, clear_contextvars

logger = structlog.stdlib.get_logger(__name__)
REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,128}")
_HEALTHCHECK_PATHS = frozenset({"/health/live", "/health/ready"})
_RUN_POLL_PATH_PATTERN = re.compile(r"^/api/v1/runs/[0-9a-fA-F-]+$")
_POLL_LOG_WINDOW_SECONDS = 15.0
_POLL_CACHE_LIMIT = 256


class RequestContextMiddleware:
    """Pure ASGI middleware binding a validated X-Request-ID and logging request metrics."""

    def __init__(self, app: ASGIApp) -> None:
        """Store the wrapped ASGI application."""
        self.app = app
        self._recent_polls: OrderedDict[tuple[str, int], float] = OrderedDict()

    def _is_repetitive_poll(self, method: str, path: str, status_code: int) -> bool:
        """Throttle repeated 2xx GET /runs/{id} status polls to DEBUG within a short window."""
        if method != "GET" or not (200 <= status_code < 300):
            return False
        if _RUN_POLL_PATH_PATTERN.fullmatch(path) is None:
            return False

        now = monotonic()
        key = (path, status_code)
        last_logged = self._recent_polls.get(key)
        if last_logged is not None and now - last_logged < _POLL_LOG_WINDOW_SECONDS:
            self._recent_polls.move_to_end(key)
            return True

        self._recent_polls[key] = now
        self._recent_polls.move_to_end(key)
        if len(self._recent_polls) > _POLL_CACHE_LIMIT:
            self._recent_polls.popitem(last=False)
        return False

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
                method = scope["method"]
                path = scope["path"]
                duration_ms = round((perf_counter() - started_at) * 1000, 2)
                if status_code is None or status_code >= 500:
                    logger.error(
                        "HTTP request failed",
                        method=method,
                        path=path,
                        status_code=status_code,
                        duration_ms=duration_ms,
                    )
                elif status_code >= 400:
                    logger.warning(
                        "HTTP request client error",
                        method=method,
                        path=path,
                        status_code=status_code,
                        duration_ms=duration_ms,
                    )
                elif 200 <= status_code < 300 and path in _HEALTHCHECK_PATHS:
                    logger.debug(
                        "Health check completed",
                        method=method,
                        path=path,
                        status_code=status_code,
                        duration_ms=duration_ms,
                    )
                elif self._is_repetitive_poll(method, path, status_code):
                    logger.debug(
                        "HTTP poll request completed",
                        method=method,
                        path=path,
                        status_code=status_code,
                        duration_ms=duration_ms,
                    )
                else:
                    logger.info(
                        "HTTP request completed",
                        method=method,
                        path=path,
                        status_code=status_code,
                        duration_ms=duration_ms,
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
