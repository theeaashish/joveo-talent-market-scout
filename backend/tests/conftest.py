from collections.abc import AsyncIterator
from importlib import import_module
from re import search

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import create_app


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def test_engine() -> AsyncIterator[AsyncEngine]:
    """Create and tear down a session-scoped async engine against TEST_DATABASE_URL."""
    settings = get_settings()
    if not settings.TEST_DATABASE_URL:
        pytest.fail("Set TEST_DATABASE_URL to a dedicated PostgreSQL test database.", pytrace=False)

    try:
        test_url = make_url(settings.TEST_DATABASE_URL)
        app_url = make_url(settings.DATABASE_URL)
    except ArgumentError:
        pytest.fail("Invalid PostgreSQL database URL.", pytrace=False)

    test_name = test_url.database
    app_name = app_url.query.get("database", app_url.database)

    if (
        test_url.drivername != "postgresql+asyncpg"
        or not test_name
        or not search(r"(^|[_-])test($|[_-])", test_name.lower())
        or test_name == app_name
    ):
        pytest.fail(
            "TEST_DATABASE_URL must use postgresql+asyncpg and name a distinct test database.",
            pytrace=False,
        )

    import_module("app.db.models")
    # Schema setup and individual tests run on different event loops.
    engine = create_async_engine(test_url, poolclass=NullPool)

    try:
        async with engine.begin() as connection:
            if await connection.scalar(text("SELECT current_database()")) != test_name:
                pytest.fail("Connected database does not match TEST_DATABASE_URL.", pytrace=False)

            await connection.run_sync(Base.metadata.create_all)

        try:
            yield engine
        finally:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.drop_all)
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def db_session(test_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """Yield a transaction-isolated AsyncSession that rolls back after each test."""
    async with test_engine.connect() as connection:
        transaction = await connection.begin()

        try:
            async with AsyncSession(
                bind=connection,
                expire_on_commit=False,
                autoflush=False,
                join_transaction_mode="create_savepoint",
            ) as session:
                yield session
        finally:
            await transaction.rollback()


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """Create a production-mode FastAPI test app with DB access blocked unless overridden."""

    async def require_test_db() -> AsyncSession:
        """Fail fast if a route requests a database session without db_client."""
        pytest.fail("Use db_client or override get_db for database-dependent requests.")

    settings = get_settings()
    monkeypatch.setattr(settings, "APP_ENV", "prod")
    monkeypatch.setattr(settings, "CORS_ORIGINS", ["http://localhost:3000"])
    monkeypatch.setattr(settings, "CORS_ALLOW_CREDENTIALS", True)

    app = create_app()
    app.dependency_overrides[get_db] = require_test_db

    return app


@pytest_asyncio.fixture
async def async_client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Yield an AsyncClient wired to the FastAPI ASGI app without DB overrides."""
    transport = ASGITransport(app=app, raise_app_exceptions=False)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
def db_client(app: FastAPI, async_client: AsyncClient, db_session: AsyncSession) -> AsyncClient:
    """Override get_db on the test app to share the rolled-back db_session."""

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        """Yield the test db_session and roll back on unhandled request exceptions."""
        try:
            yield db_session
        except BaseException:
            await db_session.rollback()
            raise

    app.dependency_overrides[get_db] = override_get_db

    return async_client


@pytest.fixture(autouse=True)
def model_window(monkeypatch):
    """Each offline case has a fresh project and a virtual rolling minute."""
    from app.providers.llm.budget import Limiter, ModelLimits

    now = 0.0

    async def advance(seconds):
        """Advance virtual limiter time instead of sleeping in offline tests."""
        nonlocal now
        now += seconds

    limiter = Limiter(ModelLimits(recent_unknown=False), clock=lambda: now, sleep=advance)
    monkeypatch.setattr("app.agent.graph.provider_limiter", lambda: limiter)

    return limiter


@pytest.fixture
def fixed_reference(monkeypatch):
    """Pin search.datetime.now() to the deterministic AS_OF fixture timestamp."""
    from datetime import datetime

    from market_cases import AS_OF

    class Reference(datetime):
        """Datetime subclass returning a fixed reference instant from now()."""

        @classmethod
        def now(cls, tz=None):
            """Return the fixed AS_OF timestamp."""
            return AS_OF

    monkeypatch.setattr("app.agent.nodes.search.datetime", Reference)


@pytest.fixture(autouse=True)
def offline_settings(monkeypatch):
    """Pin TTL and cursor signing settings to deterministic offline test values."""
    from pydantic import SecretStr

    monkeypatch.setattr(get_settings(), "PAUSE_TTL_HOURS", 24)
    monkeypatch.setattr(get_settings(), "HISTORY_TTL_HOURS", 24)
    monkeypatch.setattr(get_settings(), "PROVIDER_TTL_HOURS", None)
    monkeypatch.setattr(get_settings(), "CURSOR_SIGNING_KEY", SecretStr("offline-only-" * 4))
