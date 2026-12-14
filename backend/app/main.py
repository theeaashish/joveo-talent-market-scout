import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI

from app.agent.checkpoints import open_store
from app.api.health import health_router
from app.api.router import api_router
from app.core.config import get_settings
from app.core.exceptions import ErrorEnvelopeCORSMiddleware, register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware, SecurityHeadersMiddleware
from app.db.session import create_db_engine, create_session_factory
from app.modules.preferences.service import Preferences
from app.modules.research import runtime
from app.modules.research.worker import open_worker

logger = structlog.get_logger(__name__)


def create_app() -> FastAPI:
    """Create and configure the FastAPI application, middleware, routers, and lifespan."""
    settings = get_settings()
    production = settings.APP_ENV == "prod"

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        """Manage DB engine, production graph, and background worker across app startup/shutdown."""
        configure_logging(settings)
        logger.info("Starting backend service", app_name=settings.APP_NAME, env=settings.APP_ENV)

        if not settings.CURSOR_SIGNING_KEY:
            logger.error("Backend startup aborted: missing CURSOR_SIGNING_KEY")
            raise RuntimeError("Configure a private CURSOR_SIGNING_KEY of at least 32 characters.")

        app.state.cursor_key = settings.CURSOR_SIGNING_KEY.get_secret_value().encode()
        engine = create_db_engine(settings)
        app.state.db_engine = engine
        app.state.db_session_factory = create_session_factory(engine)

        try:
            async with (
                open_store(settings.DATABASE_URL) as store,
                runtime.production_graph(settings) as graph,
                open_worker(
                    settings.DATABASE_URL,
                    app.state.db_session_factory,
                    graph,
                    settings.HISTORY_TTL_HOURS,
                ) as worker,
            ):
                app.state.preferences = Preferences(store)
                app.state.worker = worker
                logger.info("Backend service ready", env=settings.APP_ENV, success=True)
                yield
        finally:
            logger.info("Backend service shutting down")
            await engine.dispose()

    app = FastAPI(
        title=settings.APP_NAME,
        debug=settings.DEBUG and settings.APP_ENV == "local",
        docs_url=None if production else "/docs",
        redoc_url=None if production else "/redoc",
        openapi_url=None if production else "/openapi.json",
        lifespan=lifespan,
    )
    app.state.admission = asyncio.Lock()
    register_exception_handlers(app)

    app.add_middleware(
        ErrorEnvelopeCORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=settings.CORS_ALLOW_CREDENTIALS,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestContextMiddleware)

    app.include_router(health_router)
    app.include_router(api_router)

    return app


# Uvicorn emits startup records before invoking the ASGI lifespan.
configure_logging(get_settings())
app = create_app()
